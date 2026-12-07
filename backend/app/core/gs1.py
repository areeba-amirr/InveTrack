"""GS1 product numbers (EAN-13, EAN-8, UPC-A, UPC-E): check digits and equivalent forms.

Used by barcode validation (saving a product) and by the product lookup (scanning / typing).
"""


def check_digit_ok(digits: str) -> bool:
    """GS1 check digit: from the right, weights 3, 1, 3, ... (excluding the check digit)."""
    body, check = [int(c) for c in digits[:-1]], int(digits[-1])
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def expand_upce(code: str) -> str | None:
    """UPC-E (8 digits, number system 0/1) -> the UPC-A (12 digits) it stands for."""
    if len(code) != 8 or not code.isdigit() or code[0] not in "01":
        return None
    n, d, check = code[0], code[1:7], code[7]
    last = d[5]
    if last in "012":
        body = d[0:2] + last + "0000" + d[2:5]
    elif last == "3":
        body = d[0:3] + "00000" + d[3:5]
    elif last == "4":
        body = d[0:4] + "00000" + d[4]
    else:
        body = d[0:5] + "0000" + last
    return n + body + check


def compress_upca(upca: str) -> str | None:
    """UPC-A (12 digits) -> its UPC-E form, if it has one."""
    if len(upca) != 12 or upca[0] not in "01":
        return None
    n, m, p, check = upca[0], upca[1:6], upca[6:11], upca[11]
    candidates = (
        n + m[0:2] + p[2:5] + m[2] + check,
        n + m[0:3] + p[3:5] + "3" + check,
        n + m[0:4] + p[4] + "4" + check,
        n + m[0:5] + p[4] + check,
    )
    return next((c for c in candidates if expand_upce(c) == upca), None)


def barcode_variants(code: str) -> list[str]:
    """The code itself first, then the other ways the same GS1 number is written.

    Camera readers report a UPC-A barcode as EAN-13 with a leading 0, and a UPC-E barcode in its
    expanded form, while people often save the 12- or 8-digit form. These are one number, so a
    product is found whichever form was saved and whichever form was scanned or typed.
    """
    variants = [code]
    if not code.isdigit():
        return variants
    upca = None
    if len(code) == 13 and code[0] == "0":
        upca = code[1:]
    elif len(code) == 12:
        upca = code
    elif len(code) == 8:
        upca = expand_upce(code)
    if upca:
        for v in (upca, "0" + upca, compress_upca(upca)):
            if v and v not in variants:
                variants.append(v)
    return variants


def gs1_valid(code: str) -> bool:
    """True if an all-digit code of 8, 12 or 13 digits is a valid GS1 number.

    8 digits may be an EAN-8 or a UPC-E: a UPC-E check digit is the check digit of the UPC-A
    it expands to, so it is checked that way.
    """
    if len(code) == 8:
        upca = expand_upce(code)
        return check_digit_ok(code) or (upca is not None and check_digit_ok(upca))
    return check_digit_ok(code)
