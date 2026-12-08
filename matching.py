def normalize(text):
    return " ".join(str(text or "").lower().replace("ё", "е").split())


def pick_reply(text, rules):
    """Первое подходящее правило. В триггере варианты через «|»: «цена|сколько стоит»."""
    haystack = normalize(text)
    if not haystack:
        return None
    for rule in rules:
        for variant in str(rule["trigger"]).split("|"):
            variant = normalize(variant)
            if variant and variant in haystack:
                return rule["reply"]
    return None
