import unicodedata

def normalize(text: str) -> str:
    text = (text or "").strip().lower()
    text = "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )
    return text

def detect_intent(text: str) -> str:
    t = normalize(text)

    if any(k in t for k in ["au revoir", "bye", "stop", "quitter", "merci"]):
        return "HANGUP"
    if any(k in t for k in ["support", "aide", "probleme", "incident", "technique"]):
        return "SUPPORT"
    if any(k in t for k in ["commercial", "vente", "devis", "prix", "tarif"]):
        return "SALES"

    return "FALLBACK"
