"""Trusted conversation state. Model outputs cannot unlock account details."""

import hmac
import json
import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Optional
from uuid import uuid4

from .provider import Decision, ProviderError, is_payment_refusal
from .observability import event, trace_turn
from .identity import digit_fragment, redact_speech, verification_digits


def borrowers():
    path = Path(__file__).parent / "data" / "borrowers.json"
    return {row["borrower_id"]: row for row in json.loads(path.read_text())}


@dataclass
class Outcome:
    borrower_id: Optional[str]
    verified: bool = False
    outcome: str = "incomplete"
    promise_to_pay_date: Optional[str] = None
    payment_link_sent: bool = False
    escalate_to_human: bool = False
    notes: str = ""
    callback_requested_for: Optional[str] = None
    payment_link_status: str = "not_offered"


class MockPayments:
    def __init__(self, mode="success"):
        self.mode = mode
        self.receipts = []

    def send(self, call_id):
        # Each call has one idempotency key. Unknown completion is not retried.
        if self.receipts:
            return self.receipts[0]
        receipt = {"idempotency_key": call_id, "mock": True,
                   "status": {"success": "sent", "failure": "failed", "timeout": "unknown"}[self.mode]}
        self.receipts.append(receipt)
        event("call", "payment.mock_result", status=receipt["status"], mock=True)
        return receipt


class Call:
    def __init__(self, borrower, interpreter, now, payments=None, knowledge=None, borrower_records=None,
                 languages=("english",)):
        if now.tzinfo is None:
            raise ValueError("Call clock must include a timezone.")
        self.borrower = borrower
        self._lookup_records = (list((borrowers() if borrower_records is None else borrower_records).values())
                                if borrower is None else [borrower])
        self.interpreter = interpreter
        self.now = now
        self.payments = payments or MockPayments()
        self.call_id = str(uuid4())
        self.result = Outcome(borrower["borrower_id"] if borrower is not None else None)
        self.stage = "verify" if borrower is not None else "lookup"
        self.done = False
        self.attempts = 0
        self.empty_turns = 0
        self.provider_errors = 0
        self.off_topic_count = 0
        self.pending_date = None
        self.pending_callback = None
        self.events = []
        self.knowledge = knowledge
        self.last_reply = None
        self.digit_buffer = ""  # digits heard so far when the ASR splits a number into pieces
        self.languages = tuple(languages)
        self.language_request = None  # "hi" or "en": the borrower asked for it, for this reply only
        self.hindi_turns = 0

    @property
    def opening(self):
        if self.borrower is None:
            return ("Hello, this is Lumen Finance. Please enter the last four digits of your "
                    "registered phone number so I can find your record. Please don't share your full number.")
        return ("Hello, this is Lumen Finance calling for %s. If that's you, please enter "
                "the last four digits of your registered phone number to verify your identity. "
                "Please don't share your full number." % self.borrower["name"])

    @property
    def verification_secrets(self):
        return tuple(row["phone_last_four"] for row in self._lookup_records)

    def safe_input(self, text):
        for secret in self.verification_secrets:
            text = redact_speech(text, secret)
        # Full phone-number-shaped input is unnecessary for this suffix-only demo.
        return re.sub(r"(?<!\w)(?:[0-9][\s().+-]*){10,}(?!\w)", "[number redacted]", text) if not self.result.verified else text

    def verified_reply(self):
        event("call", "verification.completed", verified=True, borrower_id=self.borrower["borrower_id"])
        self.result.verified = True
        self.stage = "intent"
        due = date.fromisoformat(self.borrower["due_date"])
        overdue = max(0, (self.now.date() - due).days)
        status = ("was due on %s and is %s days overdue" % (due.strftime("%B %d, %Y"), overdue)
                  if overdue else "is due on %s" % due.strftime("%B %d, %Y"))
        return ("Thank you for verifying. Your %s EMI of %s rupees %s. "
                "What are your plans for the payment?" %
                (self.borrower["loan_type"], format(self.borrower["emi_amount"], ","), status))

    def note(self, text):
        if text in self.result.notes:
            return
        self.result.notes = (self.result.notes + " " + text).strip()

    REPEAT_PHRASES = frozenset((
        "repeat", "repeat that", "repeat it", "please repeat", "can you repeat", "can you repeat that",
        "could you repeat", "could you repeat that", "say that again", "say it again", "can you say that again",
        "could you say that again", "come again", "pardon", "pardon me", "sorry", "what", "what was that",
        "what did you say", "once more", "one more time", "say again", "i didn't catch that",
        "i did not catch that", "i couldn't hear you", "can you say it again",
        "phir se boliye", "fir se boliye", "dobara boliye", "phir se bolo", "dobara bolo", "kya kaha",
        "फिर से बोलिए", "दोबारा बोलिए", "फिर से बोलो", "क्या कहा", "क्या"))

    def is_repeat_request(self, text):
        words = " ".join(re.sub(r"[^\w\s']", " ", text.lower()).split())
        return words in self.REPEAT_PHRASES or bool(re.fullmatch(r"(?:please )?repeat(?: that| it| the question)?(?: please)?", words))

    def record_turn_language(self, language):
        """Called by the voice layer with the language the ASR heard for this turn."""
        if language == "hi":
            self.hindi_turns += 1
            if self.hindi_turns == 1:
                self.note("Borrower spoke Hindi.")

    def remember(self, reply):
        """Keep the last spoken reply so a repeat request can replay it."""
        if reply:
            self.last_reply = reply
        return reply

    def close(self, outcome, note, message):
        self.result.outcome = outcome
        self.note(note)
        self.done = True
        return message

    def context(self):
        # No borrower record, verification answer, or raw transcript enters the LLM.
        return {"stage": self.stage, "verified": self.result.verified,
                "call_time": self.now.isoformat(), "pending_date": self.pending_date,
                "pending_callback": self.pending_callback,
                "outcome": self.result.outcome,
                "promise_to_pay_date": self.result.promise_to_pay_date}

    def local_step(self, text):
        """Handle local turns; None means an LLM decision is required."""
        if self.done:
            return "This conversation has ended."
        if not text.strip():
            self.digit_buffer = ""
            self.empty_turns += 1
            if self.empty_turns >= 2:
                return self.close(self.result.outcome, "Ended after two empty turns.",
                                  "I'll end the conversation here. Thank you.")
            return "Are you still there? You can ask me to stop at any time."
        self.empty_turns = 0
        if self.is_repeat_request(text):
            # A repeat is not an off-topic question: replay the last prompt, no state change.
            event("call", "call.repeat", stage=self.stage)
            return "Sure. " + (self.last_reply or self.opening)
        if text.strip().lower() in ("/stop", "stop", "stop calling", "end the call"):
            return self.close("stopped", "Borrower asked to stop.", "Of course. I'll end the conversation. Goodbye.")
        if self.result.verified and is_payment_refusal(text):
            # The known refusal utterances must not become a model-selected stop.
            event("call", "call.local_intent", intent="refuse_payment")
            return self.apply(Decision("refuse_payment"))
        if self.result.verified and text.lower().strip(" .!?,") in ("are you there", "hello", "can you hear me"):
            return ("Yes, I'm here. Would you like human follow-up?" if self.stage == "refusal" else
                    "Yes, I'm here. " + ("How can I help with this reminder?" if self.result.verified else
                                         "Please enter the last four digits of your registered phone number."))
        if self.stage in ("lookup", "verify"):
            fragment = digit_fragment(text)
            if fragment:
                combined = self.digit_buffer + fragment
                if len(combined) < 4:
                    # Part of a number: wait for the rest instead of counting a failed attempt.
                    self.digit_buffer = combined
                    event("call", "verification.partial_digits", digits=len(combined))
                    return ""
                self.digit_buffer = ""
                text = combined
            else:
                self.digit_buffer = ""
            digits = verification_digits(text)
            if re.fullmatch(r"[0-9]{4}", digits):
                if self.stage == "lookup":
                    matches = [row for row in self._lookup_records if hmac.compare_digest(digits, row["phone_last_four"])]
                    if len(matches) == 1:
                        self.borrower = matches[0]
                        self.result.borrower_id = self.borrower["borrower_id"]
                        event("call", "borrower.lookup_matched", borrower_id=self.result.borrower_id)
                        return self.verified_reply()
                    if len(matches) > 1:
                        event("call", "borrower.lookup_failed", reason="ambiguous")
                        self.result.escalate_to_human = True
                        return self.close("verification_failed", "Ambiguous lookup; human assistance needed.",
                                          "I couldn't identify a unique record from those digits. Please contact human support for help. Goodbye.")
                    event("call", "borrower.lookup_failed", reason="not_found")
                    return self.verification_failed()
                if hmac.compare_digest(digits, self.borrower["phone_last_four"]):
                    return self.verified_reply()
                return self.verification_failed()
            if re.fullmatch(r"[0-9\s()+.,-]+", text):
                # Full phone numbers/malformed digit input stay out of LLM requests.
                return self.verification_failed()
        return None

    @trace_turn("terminal")
    def step(self, text):
        reply = self.local_step(text)
        if reply is not None:
            return self.remember_unless_repeat(text, reply)
        try:
            decision = self.interpreter.interpret(self.safe_input(text), self.context())
        except ProviderError:
            return self.remember(self.provider_failed())
        if self.should_search_knowledge(decision):
            try:
                result = self.knowledge.answer(self.safe_input(text), brief=True)
                return self.remember(self.knowledge_reply(result))
            except (ProviderError, ValueError, OSError):
                return self.remember(self.knowledge_failed())
        return self.remember(self.apply(decision))

    def remember_unless_repeat(self, text, reply):
        return reply if self.is_repeat_request(text) else self.remember(reply)

    def should_search_knowledge(self, decision):
        allowed = (decision.intent == "knowledge" and not decision.hardship and not decision.dispute
                   and self.result.verified and not self.done and self.knowledge is not None)
        event("call", "call.route", intent=decision.intent, route="rag" if allowed else "trusted_state",
              verified=self.result.verified, knowledge_enabled=self.knowledge is not None)
        return allowed

    def knowledge_reply(self, result):
        # Sources are retained for inspection, never read aloud as raw tool output.
        self.events.append({"tool": "search_lumen_knowledge", "sources": result.get("sources", []),
                            **result.get("timings", {})})
        if not result.get("sources"):
            return "I don't have enough approved information to answer that. Would you like human follow-up?"
        answer = re.sub(r'\[S\d+\]', '', result["answer"]).strip()
        prompts = {"confirm_date": " Shall we continue confirming your payment date?",
                   "link": " Would you like the mock payment link?"}
        return answer + prompts.get(self.stage, "")

    def knowledge_failed(self):
        event("rag", "rag.fallback", level=logging.WARNING, reason="lookup_unavailable")
        self.events.append({"tool": "search_lumen_knowledge", "status": "failed"})
        return "I couldn't check the approved information just now. We can continue the reminder, or I can note a request for human follow-up."

    def provider_failed(self):
        event("llm", "llm.fallback", level=logging.WARNING, consecutive_errors=self.provider_errors + 1)
        self.provider_errors += 1
        if self.provider_errors >= 2:
            outcome = self.result.outcome if self.result.outcome != "incomplete" else "technical_failure"
            return self.close(outcome, "Conversation ended after provider failures.",
                              "I'm having a technical problem, so I'll end here. Thank you.")
        return "I'm having a technical problem. Please try again, or type /stop to end."

    def verification_failed(self):
        event("call", "verification.failed", attempts=self.attempts + 1)
        self.attempts += 1
        if self.stage == "lookup":
            if self.attempts >= 2:
                return self.close("verification_failed", "No unique borrower identified; lookup ended.",
                                  "I couldn't find a matching record, so I can't discuss account information. Goodbye.")
            return "I couldn't find a matching record. Please enter the last four digits of your registered phone number once more."
        if self.attempts >= 2:
            return self.close("verification_failed", "Identity verification was not completed.",
                              "I couldn't verify your identity, so I can't discuss account information. Goodbye.")
        return "I couldn't verify that. Please enter the last four digits of your registered phone number once more."

    def apply(self, d):
        event("call", "call.apply_decision", intent=d.intent, hardship=d.hardship, dispute=d.dispute)
        intent = d.intent
        if intent in ("refuse_payment", "off_topic") and (d.hardship or d.dispute):
            intent = "dispute" if d.dispute else "hardship"
        if d.hardship or d.dispute or intent in ("hardship", "dispute", "human"):
            self.result.escalate_to_human = True
        if d.hardship:
            self.note("Financial hardship reported; human follow-up flagged.")
        if d.dispute:
            self.note("Dispute reported; human review flagged.")
        if intent == "stop":
            return self.close("stopped", "Borrower asked to stop.", "Of course. I'll end the conversation. Goodbye.")
        if intent in ("wrong_number", "third_party"):
            return self.close(intent, "Wrong recipient or third party answered.",
                              "I'm sorry for the interruption. I can't share personal information. Goodbye.")
        if intent == "human":
            return self.close("human_requested", "Human follow-up requested; no transfer performed.",
                              "I've noted your request for human follow-up. I can't connect a person here. Thank you.")
        if intent in ("hardship", "dispute"):
            self.stage = "followup"
            self.result.outcome = intent
            self.note("%s reported; human follow-up flagged." % intent.capitalize())
            return ("I'm sorry you're dealing with this. I've flagged this for human follow-up; "
                    "I can't promise a change to your terms. Is there anything else about this call?")
        if intent == "off_topic":
            return self.off_topic()
        if intent == "refuse_payment" and self.result.verified:
            if self.stage == "refusal":
                return "I understand. I won't press for payment. Would you like human follow-up?"
            self.stage = "refusal"
            self.pending_date = None
            self.result.outcome = "payment_refused"
            self.note("Borrower declined payment; no date or link consent inferred.")
            return "I understand you don't want to make a payment. Would you like human follow-up to discuss your concern?"
        if self.stage == "refusal" and intent == "confirm":
            self.result.escalate_to_human = True
            return self.close("human_requested", "Human follow-up accepted after payment refusal; no live transfer.",
                              "I've noted your request for human follow-up. Thank you. Goodbye.")
        if self.stage == "refusal" and intent == "decline":
            return self.close("payment_refused", "Human follow-up declined after payment refusal.",
                              "Understood. I won't press you. Thank you for your time. Goodbye.")
        if intent == "language":
            requested = (d.language or "").lower()
            if requested == "english":
                self.language_request = "en"
                return "We can continue in English. " + (self.opening if not self.result.verified else "How can I help with the reminder?")
            if requested == "hindi" and "hindi" in self.languages:
                self.language_request = "hi"
                self.note("Borrower asked to continue in Hindi.")
                return "Sure, we can continue in Hindi. " + self.STAGE_PROMPTS.get(self.stage, "How can I help with the reminder?")
            self.result.escalate_to_human = True
            return self.close("language_unsupported", "Requested language unavailable in Phase 1; follow-up flagged.",
                              "This prototype supports English only. I've noted a request for language assistance. Thank you.")
        if intent == "callback":
            self.stage = "callback"
            self.result.outcome = "callback_requested"
            self.pending_callback = self.valid_callback(d.callback_at)
            if self.pending_callback:
                return "Should I note %s as your preferred callback time?" % self.pending_callback
            return "What date and time would suit you? I can record a preference, but can't schedule a call here."
        if self.stage == "callback":
            candidate = self.valid_callback(d.callback_at)
            if candidate:
                self.pending_callback = candidate
                return "Should I note %s as your preferred callback time?" % candidate
            if intent == "confirm" and self.pending_callback:
                self.result.callback_requested_for = self.pending_callback
                return self.close("callback_requested", "Confirmed callback preference; not scheduled.",
                                  "I've recorded that preference. A callback has not been scheduled. Thank you.")
            if intent == "decline":
                self.pending_callback = None
            return "Please give a specific callback date and time, or type /stop to end."
        if self.stage == "followup" and intent in ("decline", "confirm"):
            return self.close(self.result.outcome, "Conversation closed.", "Thank you for your time. Goodbye.")
        if not self.result.verified:
            return self.verification_failed()
        if intent == "knowledge":
            return self.knowledge_failed()
        if intent == "already_paid":
            return self.close("already_paid_reported", "Borrower reports payment; settlement not verified.",
                              "Thank you for letting me know. I've recorded that you report paying; I haven't verified settlement. Goodbye.")
        if self.stage == "intent" and intent == "decline":
            return "Understood. Are you declining payment, or would you like to end this call?"
        if intent == "promise":
            try:
                candidate = date.fromisoformat(d.date or "")
                if candidate < self.now.date():
                    raise ValueError
            except ValueError:
                return "What specific future date do you mean? I'll confirm it with you."
            self.pending_date = candidate.isoformat()
            self.stage = "confirm_date"
            return "To confirm, do you intend to pay on %s?" % candidate.strftime("%B %d, %Y")
        if self.stage == "confirm_date":
            if intent == "confirm":
                self.result.promise_to_pay_date = self.pending_date
                self.result.outcome = "promise_to_pay"
                self.note("Payment promise confirmed for %s." % self.pending_date)
                return self.offer_link()
            if intent == "decline":
                self.pending_date = None
                self.stage = "intent"
                return "What date would you like me to note instead?"
            return "Please confirm that date, or tell me a different date."
        if intent == "on_time":
            if self.now.date() > date.fromisoformat(self.borrower["due_date"]):
                return "What specific payment date would you like me to note?"
            self.result.outcome = "will_pay_on_time"
            self.note("Borrower intends to pay on time.")
            return self.offer_link()
        if self.stage == "link" and intent in ("confirm", "accept_link", "decline"):
            if intent == "decline":
                self.result.payment_link_status = "declined"
                return self.close(self.result.outcome, "Payment link declined.", "Understood. Thank you for your time. Goodbye.")
            receipt = self.payments.send(self.call_id)
            self.result.payment_link_status = receipt["status"]
            self.result.payment_link_sent = receipt["status"] == "sent"
            self.note("Mock payment-link result: %s; no real message sent." % receipt["status"])
            message = {"sent": "The mock send succeeded; no real message was sent.",
                       "failed": "The mock send failed; no successful send was recorded.",
                       "unknown": "The mock send timed out; delivery is unknown, so I won't retry it."}[receipt["status"]]
            return self.close(self.result.outcome, "", message + " Thank you. Goodbye.")
        return ("I can help with this reminder. Have you paid, do you have a payment date in mind, "
                "or would you prefer human follow-up?")

    STAGE_PROMPTS = {
        "lookup": "Please enter the last four digits of your registered phone number.",
        "verify": "Please enter the last four digits of your registered phone number.",
        "intent": "Have you paid, do you have a payment date in mind, or would you prefer human follow-up?",
        "confirm_date": "Please confirm that date, or tell me a different date.",
        "link": "Would you like me to simulate sending a payment link? No real message will be sent.",
        "callback": "Please give a specific callback date and time.",
        "refusal": "Would you like human follow-up?",
        "followup": "Is there anything else about this call?",
    }

    def off_topic(self):
        """Politely decline unrelated chat and return to the open question. No state change."""
        self.off_topic_count += 1
        event("call", "call.off_topic", count=self.off_topic_count, stage=self.stage)
        self.events.append({"off_topic": self.off_topic_count, "stage": self.stage})
        if self.off_topic_count == 1:
            self.note("Off-topic questions declined.")
        prompt = self.STAGE_PROMPTS.get(self.stage, "How can I help with the reminder?")
        if self.off_topic_count >= 3:
            return ("I can only help with this EMI reminder. " + prompt +
                    " You can also ask for human follow-up, or say stop to end the call.")
        return "I'm sorry, I can only help with this EMI reminder, so I can't help with that. " + prompt

    def offer_link(self):
        self.stage = "link"
        self.result.payment_link_status = "offered"
        return "Would you like me to simulate sending a payment link? No real message will be sent."

    def valid_callback(self, value):
        try:
            parsed = datetime.fromisoformat(value or "")
            return parsed.isoformat() if parsed.tzinfo and parsed > self.now else None
        except ValueError:
            return None

    def record(self):
        return {"call_id": self.call_id, "call_time": self.now.isoformat(),
                "mode": getattr(self.interpreter, "model", "test"),
                "outcome": asdict(self.result), "mock_receipts": self.payments.receipts,
                "turn_timings": self.events, "evidence": "terminal text only"}
