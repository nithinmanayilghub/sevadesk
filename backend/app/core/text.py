# Small text helpers that more than one module uses: the Agent's chat and the Owner Assistant. They
# live here, so a change in the chat code cannot change the Owner's answers. Pure code.


def format_rupees(paise: int) -> str:
    """Money the Indian way: ₹1,499 and ₹1,00,000 (last 3 digits, then groups of 2).

    No ".00" for whole rupees, like the frontend's formatRupees (frontend/src/lib/money.ts)."""
    rupees, rest = divmod(paise, 100)
    digits = str(rupees)
    head, groups = digits[:-3], [digits[-3:]]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = "₹" + ",".join(groups)
    return text if rest == 0 else f"{text}.{rest:02d}"


def has_devanagari(text: str) -> bool:
    """True when the text has any Devanagari character (a letter, a vowel sign, or a danda)."""
    return any(is_devanagari(char) for char in text)


def is_devanagari(char: str) -> bool:
    code = ord(char)
    return 0x0900 <= code <= 0x097F or 0xA8E0 <= code <= 0xA8FF  # Devanagari, Devanagari Extended
