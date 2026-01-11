from . import prompts

def prompt_for_intent(intent: str) -> str:
    if intent == "SUPPORT":
        return prompts.SUPPORT
    if intent == "SALES":
        return prompts.SALES
    if intent == "HANGUP":
        return prompts.GOODBYE
    return prompts.FALLBACK
