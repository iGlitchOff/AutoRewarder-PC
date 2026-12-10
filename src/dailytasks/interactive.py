"""Quizzes, polls and This-or-That on an already-opened Bing/Rewards page."""

import time
from contextlib import contextmanager

from selenium.common.exceptions import (
    ElementClickInterceptedException,
    StaleElementReferenceException,
    WebDriverException,
)
from urllib3.exceptions import HTTPError

from ..utils import wait_or_stop

# Classic Rewards quiz / poll / this-or-that plus the newer Daily Set
# conversation quizzes (form=dsetqu / WQOskey).
_START_SELECTORS = (
    "#rqStartQuiz",
    "#startQuiz",
    "input[id='rqStartQuiz']",
    "input[name='rqStartQuiz']",
    "#rqStartQuizBtn",
)
_COMPLETE_SELECTORS = (
    "#quizCompleteContainer",
    "#quizComplete498498498",
    ".cico.rqDone",
    "[class*='quizComplete']",
)
_OPTION_SELECTORS = (
    "[id^='rqAnswerOption']",
    "#currentQuestionContainer .rqOption",
    ".rqOption",
    "#btoption0",
    "#btoption1",
    "[id^='btoption']",
    ".btOption",
    ".bt_poll .btOption",
    "#currentQuestionContainer .btOptions .btOption",
    "[data-correct='True']",
    "[iscorrect='True']",
    "[iscorrect='true']",
)
_NEXT_SELECTORS = (
    "#nextQuestionbtn",
    "input[id='nextQuestionbtn']",
    "[class*='nextQuestion']",
    "input[value='Next']",
    "input[value='Siguiente']",
    "button[aria-label='Next']",
    "button[aria-label='Siguiente']",
)


# One synchronous read of the document per round, instead of probing
# each visible button with several WebDriver calls.
_QUIZ_STATE = """
const [done, start, options, next] = arguments;
const visible = (selector) => Array.from(document.querySelectorAll(selector)).filter(el => {
    const box = el.getBoundingClientRect();
    const css = getComputedStyle(el);
    return box.width > 0 && box.height > 0 && css.visibility !== 'hidden' &&
        css.display !== 'none' && !el.closest('[hidden], [aria-hidden="true"]');
});
const enabled = (el) => !el.disabled && el.getAttribute('aria-disabled') !== 'true';
const answerNodes = visible(options).filter(enabled);
const answers = answerNodes.length ? answerNodes :
    visible(".b_syc_ans, [class*='quizOption'], [data-tag*='quiz'][role='option']")
        .filter(enabled);
const answer = answers.find(el => ['data-correct', 'iscorrect', 'data-iscorrect'].some(
    key => /^(true|1|yes)$/i.test(el.getAttribute(key) || ''))) ||
    answers[Math.floor(Math.random() * answers.length)] || null;
const question = document.querySelector('#currentQuestionContainer, .b_syc_q, [class*="quizQuestion"]');
const fingerprint = [
    location.href, question ? question.textContent.trim().slice(0, 300) : '',
    answers.map(el => [el.id, (el.textContent || el.value || '').trim().slice(0, 100)])
];
return {
    done: visible(done).length > 0, start: visible(start).find(enabled) || null,
    next: visible(next).find(enabled) || null, answer, fingerprint: JSON.stringify(fingerprint)
};
"""
_SELECTOR_GROUPS = tuple(
    ", ".join(group)
    for group in (
        _COMPLETE_SELECTORS,
        _START_SELECTORS,
        _OPTION_SELECTORS,
        _NEXT_SELECTORS,
    )
)


class _QuizDeadline(Exception):
    pass


@contextmanager
def _bounded_requests(driver, deadline, stop_event):
    executor = getattr(driver, "command_executor", None)
    config = getattr(executor, "client_config", None)
    if config is None:
        config = getattr(executor, "_client_config", None)
    original = getattr(config, "timeout", None)

    def call(fn, *args):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (stop_event is not None and stop_event.is_set()):
            raise _QuizDeadline()
        if config is not None:
            config.timeout = min(5.0, remaining, original or 5.0)
        return fn(*args)

    try:
        yield call
    finally:
        if config is not None:
            config.timeout = original


def complete_if_interactive(
    driver, log=None, stop_event=None, human=None, max_rounds=12, max_seconds=35
):
    """Handle an opened quiz, returning promptly when it stops advancing.

    True means the page showed its completion marker. A timed-out or
    unrecognized quiz is left unconfirmed for the dashboard to verify.
    """
    if driver is None or (stop_event is not None and stop_event.is_set()):
        return False
    deadline = time.monotonic() + max_seconds
    announced = False
    previous = None
    last_clicked = None
    unchanged = 0
    try:
        with _bounded_requests(driver, deadline, stop_event) as call:
            for _ in range(max_rounds):
                state = call(driver.execute_script, _QUIZ_STATE, *_SELECTOR_GROUPS)
                if state["done"]:
                    if log:
                        log("Interactive task: completion marker found.")
                    return True

                target = state["start"] or state["next"] or state["answer"]
                if target is None and not announced:
                    return False
                if not announced:
                    announced = True
                    if log:
                        log("Interactive task: quiz/poll detected - answering.")

                step = (state["fingerprint"], bool(state["start"]), bool(state["next"]))
                if step != previous:
                    previous, unchanged = step, 0
                elif target is None or step == last_clicked:
                    unchanged += 1
                    if unchanged >= 3:
                        if log:
                            log(
                                "[WARNING] Interactive task did not advance; leaving unconfirmed."
                            )
                        return False
                if target is not None and step != last_clicked:
                    try:
                        call(target.click)
                        last_clicked = step
                    except (
                        StaleElementReferenceException,
                        ElementClickInterceptedException,
                    ):
                        # The SPA may replace the card mid-render. Read it once more.
                        pass

                delay = min(0.8, max(0.0, deadline - time.monotonic()))
                if wait_or_stop(delay, stop_event):
                    return False
    except (HTTPError, WebDriverException, TimeoutError, _QuizDeadline) as exc:
        if log and not (stop_event is not None and stop_event.is_set()):
            log(
                f"[WARNING] Interactive task not confirmed ({type(exc).__name__}); continuing."
            )
        return False
    if log and announced:
        log("[WARNING] Interactive task reached its retry limit; leaving unconfirmed.")
    return False
