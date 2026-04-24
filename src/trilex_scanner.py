# trilex_scanner.py
import sys
import re
from collections import defaultdict, namedtuple

Token = namedtuple("Token", ["line", "lexeme", "type"])

# ---------------------------
# Language / token settings
# ---------------------------

KEYWORDS = {
    "start", "stop", "final", "fixed", "give", "try", "alt",
    "count", "check", "read", "print", "valid", "invalid", "next", "test",
    "handle", "switch", "unsigned", "signed",
    "value", "word", "text", "logic", "frac", "dfrac",
    "null", "main", "case", "default", "to", "import"
}
RESERVED_WORDS = {kw: "KEYWORD" for kw in KEYWORDS}

# Operators / punctuation
ARITH_OPS = {"+", "-", "*", "/", "%", "^"}
REL_OPS_2 = {"==", "!:", "<:", ">:"}  # multi-char relational
ASSIGN = {":"}

# Logical
LOGIC_WORDS = {"AND", "OR"}            # word operators
LOGIC_LITERALS = {"valid", "invalid"}  # boolean literals
LOGIC_NOT_CHAR = "!"                   # unary logical-not

# Function markers
FUNC_MARKERS_3 = {"$$~": "FUNC_PARAM_EMPTY"}  # must check 3-char first
FUNC_MARKERS_2 = {"$~": "FUNC_PARAM_END"}
FUNC_MARKERS_1 = {"$": "FUNC_PARAM_START"}

# Grouping / separators
PUNCT = {";", ","}
GROUPING = {"(", ")", "[", "]"}

# Regex patterns
IDENT_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
# Support "123", "-10", "3.14", "-0.5", "2e-3", "-1.2E+5"
FLOAT_LIKE = re.compile(r"""
    ^-?(
        (?:\d+\.\d+)(?:[eE][+-]?\d+)?   # 12.34, 12.34e+5
        | (?:\d+)(?:[eE][+-]?\d+)       # 12e-3
    )$
""", re.X)
INT_LIKE = re.compile(r'^-?\d+$')
STRING_RE = re.compile(r'^"([^"\\]|\\.)*"$')

ERROR_TABLE = {
    0: "Invalid identifier (must start with letter/underscore, not a keyword, no special chars).",
    1: "Invalid number literal.",
    2: "Invalid string literal."
}

symbol_table = defaultdict(list)
tokens = []
_current_index = 0   # for token-by-token access


# ---------------- Utility Checkers ----------------
def is_keyword(s): return s in RESERVED_WORDS
def is_identifier(s): return bool(IDENT_RE.match(s)) and not is_keyword(s)
def is_integer(s): return bool(INT_LIKE.match(s))
def is_float(s): return bool(FLOAT_LIKE.match(s))
def is_string_literal(s): return bool(STRING_RE.match(s))
def add_token(line, lexeme, typ): tokens.append(Token(line, lexeme, typ))


# ---------------- Main Scanner ----------------
def scan_file(path):
    global tokens, symbol_table
    tokens = []
    symbol_table = defaultdict(list)

    with open(path, 'r', encoding='utf-8') as f:
        data = f.read()

    i = 0
    n = len(data)
    line = 1
    buf = ""

    def flush_buf():
        """Flush pending word/identifier buffer into a token."""
        nonlocal buf
        if not buf:
            return
        lex = buf

        # First: logic word ops and logic literals override generic KEYWORD
        if lex in LOGIC_WORDS:
            add_token(line, lex, "LOGIC_OP")
        elif lex in LOGIC_LITERALS:
            add_token(line, lex, "LOGIC_LIT")
        elif is_keyword(lex):
            add_token(line, lex, "KEYWORD")
        elif is_identifier(lex):
            add_token(line, lex, "IDENTIFIER")
            symbol_table[lex].append(line)
        elif is_integer(lex):
            add_token(line, lex, "INTEGER")
        elif is_float(lex):
            add_token(line, lex, "FLOAT")
        else:
            add_token(line, lex, "INVALID_TOKEN (err0)")
        buf = ""

    while i < n:
        ch = data[i]

        # Whitespace
        if ch.isspace():
            flush_buf()
            if ch == '\n':
                line += 1
            i += 1
            continue

        # ---------------- Comments ----------------
        # Single-line: { ... }
        # Multi-line: {" ... "}
        if ch == '{':
            flush_buf()
            # Multi-line comment: {" ... "}
            if i + 1 < n and data[i + 1] == '"':
                i += 2  # skip {"
                while i + 1 < n and not (data[i] == '"' and data[i + 1] == '}'):
                    if data[i] == '\n':
                        line += 1
                    i += 1
                # consume closing "}
                i = min(i + 2, n)
            else:
                # Single-line style { ... } (we still count newlines if present)
                i += 1
                while i < n and data[i] != '}':
                    if data[i] == '\n':
                        line += 1
                    i += 1
                i = min(i + 1, n)  # consume closing }
            continue

        # String literals: " ... " (with escapes)
        if ch == '"':
            flush_buf()
            start_line = line
            lit = '"'
            i += 1
            while i < n:
                c = data[i]
                lit += c
                if c == '\\' and i + 1 < n:
                    lit += data[i + 1]
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    break
                if c == '\n':
                    line += 1
                i += 1
            if is_string_literal(lit):
                add_token(start_line, lit, "STRING_LITERAL")
            else:
                add_token(start_line, lit, "INVALID_STRING (err2)")
            continue

        # ---------- Multi-character tokens (check longest first) ----------
        # Function markers (3 then 2)
        if i + 2 < n:
            three = data[i:i + 3]
            if three in FUNC_MARKERS_3:
                flush_buf()
                add_token(line, three, FUNC_MARKERS_3[three])
                i += 3
                continue

        if i + 1 < n:
            two = data[i:i + 2]
            # $~ end-of-params
            if two in FUNC_MARKERS_2:
                flush_buf()
                add_token(line, two, FUNC_MARKERS_2[two])
                i += 2
                continue
            # Relational 2-char ops
            if two in REL_OPS_2:
                flush_buf()
                add_token(line, two, "REL_OP")
                i += 2
                continue

        # ---------- Numbers (signed/unsigned; int/float/exponent) ----------
        # NOTE: If a number is immediately followed by letters/underscores without space,
        #       we consume the *entire* run of [num][letters/digits/_]* and mark INVALID_TOKEN (err0).
        #       This makes '45value', '-10abc', '3.14foo' a single invalid identifier token.

        # Signed number: '-' followed by digit → treat as a number literal (with invalid-id check)
        if ch == '-' and i + 1 < n and data[i + 1].isdigit():
            flush_buf()
            start = i
            i += 1  # consume '-'
            # integer part
            while i < n and data[i].isdigit():
                i += 1
            # optional fraction
            if i < n and data[i] == '.':
                j = i + 1
                if j < n and data[j].isdigit():
                    i = j
                    while i < n and data[i].isdigit():
                        i += 1
            # optional exponent
            if i < n and data[i] in 'eE':
                j = i + 1
                if j < n and data[j] in '+-':
                    j += 1
                if j < n and data[j].isdigit():
                    i = j + 1
                    while i < n and data[i].isdigit():
                        i += 1
            # invalid identifier after number
            j = i
            if j < n and (data[j].isalpha() or data[j] == "_"):
                j += 1
                while j < n and (data[j].isalnum() or data[j] == "_"):
                    j += 1
                lex = data[start:j]
                add_token(line, lex, "INVALID_TOKEN (err0)")
                i = j
                continue

            lex = data[start:i]
            if is_float(lex):
                add_token(line, lex, "FLOAT")
            elif is_integer(lex):
                add_token(line, lex, "INTEGER")
            else:
                add_token(line, lex, "INVALID_NUMBER (err1)")
            continue

        # Unsigned number: starts with digit (with invalid-id check)
        if ch.isdigit():
            flush_buf()
            start = i
            while i < n and data[i].isdigit():
                i += 1
            # optional fraction
            if i < n and data[i] == '.':
                j = i + 1
                if j < n and data[j].isdigit():
                    i = j
                    while i < n and data[i].isdigit():
                        i += 1
            # optional exponent
            if i < n and data[i] in 'eE':
                j = i + 1
                if j < n and data[j] in '+-':
                    j += 1
                if j < n and data[j].isdigit():
                    i = j + 1
                    while i < n and data[i].isdigit():
                        i += 1
            # invalid identifier after number
            j = i
            if j < n and (data[j].isalpha() or data[j] == "_"):
                j += 1
                while j < n and (data[j].isalnum() or data[j] == "_"):
                    j += 1
                lex = data[start:j]
                add_token(line, lex, "INVALID_TOKEN (err0)")
                i = j
                continue

            lex = data[start:i]
            if is_float(lex):
                add_token(line, lex, "FLOAT")
            elif is_integer(lex):
                add_token(line, lex, "INTEGER")
            else:
                add_token(line, lex, "INVALID_NUMBER (err1)")
            continue

        # ---------- Single-character tokens ----------
        # Function marker '$'
        if ch in FUNC_MARKERS_1:
            flush_buf()
            add_token(line, ch, FUNC_MARKERS_1[ch])
            i += 1
            continue

        # Logical NOT '!'
        if ch == LOGIC_NOT_CHAR:
            # It might start a two-char '!:', but we handled 2-char earlier.
            flush_buf()
            add_token(line, ch, "LOGIC_NOT")
            i += 1
            continue

        # Arithmetic / assign / relational single-char (<, >, =)
        if ch in ARITH_OPS or ch in ASSIGN or ch in {">", "<", "="}:
            flush_buf()
            if ch in ARITH_OPS:
                add_token(line, ch, "ARITH_OP")
            elif ch in ASSIGN:
                add_token(line, ch, "ASSIGN")
            else:
                # single-char relation fallback
                add_token(line, ch, "REL_OP")
            i += 1
            continue

        # Grouping and punctuation
        if ch in GROUPING or ch in PUNCT:
            flush_buf()
            if ch == "(":
                add_token(line, ch, "LPAREN")
            elif ch == ")":
                add_token(line, ch, "RPAREN")
            elif ch == "[":
                add_token(line, ch, "LBRACKET")
            elif ch == "]":
                add_token(line, ch, "RBRACKET")
            elif ch in PUNCT:
                add_token(line, ch, "PUNCT")
            i += 1
            continue

        # Identifiers/keywords (letters/underscore start) — build buffer
        if ch.isalpha() or ch == "_":
            buf += ch
            i += 1
            while i < n and (data[i].isalnum() or data[i] == "_"):
                buf += data[i]
                i += 1
            continue

        # Unknown character
        flush_buf()
        add_token(line, ch, "UNKNOWN")
        i += 1

    flush_buf()
    return tokens


# -------- Token-by-token API for Parser --------
def init_scanner(path):
    """
    Scan the given file and reset internal pointer so that the parser
    can pull tokens one-by-one using get_next_token().
    """
    global _current_index, tokens, symbol_table
    toks = scan_file(path)
    _current_index = 0
    return toks  # optional: still returns full list if needed


def get_next_token():
    """
    Return the next token for the parser.
    When no tokens remain, returns EOF token: Token(-1, "EOF", "EOF").
    """
    global _current_index, tokens
    if _current_index < len(tokens):
        tok = tokens[_current_index]
        _current_index += 1
        return tok
    return Token(-1, "EOF", "EOF")


def peek_token():
    """
    Peek at the current token without consuming it.
    Returns EOF token when all tokens are consumed.
    """
    global _current_index, tokens
    if _current_index < len(tokens):
        return tokens[_current_index]
    return Token(-1, "EOF", "EOF")


# ---------------- Printing Results ----------------
def print_results(tokens):
    print("------ TOKEN STREAM ------")
    for t in tokens:
        print(f"Line {t.line:3}: {t.lexeme!r} -> {t.type}")
    print("------ END TOKEN STREAM ------\n")

    print("RESERVED WORDS TABLE:")
    for k in sorted(RESERVED_WORDS):
        print(f"  {k:10} -> KEYWORD")
    print()

    print("SYMBOL TABLE (identifiers -> line numbers):")
    for ident, lines in sorted(symbol_table.items()):
        print(f"  {ident:15} -> {sorted(set(lines))}")
    print()

    print("ERROR TABLE:")
    for code, msg in ERROR_TABLE.items():
        print(f"  {code}: {msg}")
    print()


# ---------------- Entry Point ----------------
def main():
    if len(sys.argv) < 2:
        print("Usage: python trilex_scanner.py <input_file>")
        return
    path = sys.argv[1]
    toks = scan_file(path)
    print_results(toks)


if __name__ == "__main__":
    main()
