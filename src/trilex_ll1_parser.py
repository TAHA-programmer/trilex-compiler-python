# trilex_ll1_parser.py
import sys
from typing import Dict, List, Set, Tuple

import trilex_scanner as scanner

Token = scanner.Token

EPSILON = "ε"
EOF_SYM = "EOF"


# -----------------------------
# Grammar (LL(1) form)
# Non-terminals are dict keys
# Terminals are strings not in grammar keys
# -----------------------------
GRAMMAR: Dict[str, List[List[str]]] = {
    # Program / top-level
    "Program": [["TopList", EOF_SYM]],

    "TopList": [["Top", "TopList"], [EPSILON]],

    # Top: imports, functions, main
    "Top": [["Import"],
            ["RetType", "TopAfterRetType"]],

    # Return type for functions / main
    "RetType": [["value"], ["word"], ["text"],
                ["logic"], ["frac"], ["dfrac"], ["null"]],

    # After we’ve consumed the return type at top level:
    #   - main function:  value/null main start ... stop
    #   - normal function: <rettype> IDENT params block
    "TopAfterRetType": [["main", "start", "StmtList", "stop"],
                        ["IDENT", "FuncRest"]],

    # Function body after name
    "FuncRest": [["FuncParams", "Block"]],

    # Function parameters
    #   f$$~           (no params)
    #   f$ value a, word b $~
    "FuncParams": [["$$~"],
                   ["$", "ParamListOpt", "$~"]],

    "ParamListOpt": [["ParamList"], [EPSILON]],

    "ParamList": [["Param", "ParamListTail"]],

    "ParamListTail": [[",", "Param", "ParamListTail"],
                      [EPSILON]],

    "Param": [["Type", "IDENT"]],

    # Types allowed for variables / params (no null)
    "Type": [["value"], ["word"], ["text"],
             ["logic"], ["frac"], ["dfrac"]],

    # import ("lib");
    "Import": [["import", "(", "STRING", ")", ";"]],

    # start ... stop block
    "Block": [["start", "StmtList", "stop"]],

    # -----------------------------
    # Statements
    # -----------------------------
    "StmtList": [["Stmt", "StmtList"], [EPSILON]],

    "Stmt": [
        ["StmtDecl"],                     # final/fixed/type decl
        ["IDENT", "StmtAfterIdent"],      # assignment, inc/dec, func call stmt
        ["print", "PrintTail", ";"],
        ["read", "ReadTail", ";"],
        ["try", "IfTail"],
        ["check", "WhileTail"],
        ["count", "ForTail"],
        ["switch", "SwitchTail"],
        ["give", "ReturnTail", ";"],
        ["exit", ";"],
        ["next", ";"],
    ],

    # Declarations / DI:
    #   final value a:10, b;
    #   value x, y: 2;
    "StmtDecl": [
        ["final", "Type", "VarDeclList", ";"],
        ["fixed", "Type", "VarDeclList", ";"],
        ["Type", "VarDeclList", ";"],
    ],

    "VarDeclList": [["VarDecl", "VarDeclListTail"]],

    "VarDeclListTail": [[",", "VarDecl", "VarDeclListTail"],
                        [EPSILON]],

    # VarDecl: id [dims] [: init]?
    "VarDecl": [["IDENT", "ArrayDimsOpt", "InitOpt"]],

    # Array dimensions: [], [expr], [expr][expr]
    "ArrayDimsOpt": [["[", "Expr", "]", "ArrayDimsOpt2"],
                     [EPSILON]],

    "ArrayDimsOpt2": [["[", "Expr", "]"],
                      [EPSILON]],

    # Optional initialization
    "InitOpt": [[":", "InitValueOrArray"],
                [EPSILON]],

    "InitValueOrArray": [["ArrayInit"],
                         ["InitValue"]],

    # value x : <expr>
    "InitValue": [["Expr"]],

    # Array initializers:
    #   [1, 2, 3]                     (1D)
    #   [[1,2],[3,4]]                 (2D)
    "ArrayInit": [["[", "ArrayInitRest"]],

    "ArrayInitRest": [
        ["[", "ArrayElements", "]", "ArrayRowsMore", "]"],  # 2D
        ["ExprList", "]"],                                  # 1D
    ],

    "ArrayRowsMore": [
        [",", "[", "ArrayElements", "]", "ArrayRowsMore"],
        [EPSILON],
    ],

    "ArrayElements": [["Expr", "ArrayElementsTail"]],

    "ArrayElementsTail": [[",", "Expr", "ArrayElementsTail"],
                          [EPSILON]],

    "ExprList": [["Expr", "ExprListTail"]],

    "ExprListTail": [[",", "Expr", "ExprListTail"],
                     [EPSILON]],

    # -----------------------------
    # Statements starting with IDENT
    #   id : expr ;
    #   id ++ ;
    #   id -- ;
    #   id$$~ ;
    #   id$ expr, expr $~ ;
    # -----------------------------
    "StmtAfterIdent": [
        [":", "Expr", ";"],      # assignment
        ["+", "+", ";"],         # ++
        ["-", "-", ";"],         # --
        ["FuncCallTail", ";"],   # function call with params
    ],

    "FuncCallTail": [
        ["$$~"],                             # f$$~
        ["$", "ArgListOpt", "$~"],           # f$ args $~
    ],

    "ArgListOpt": [["ArgList"],
                   [EPSILON]],

    "ArgList": [["Expr", "ArgListTail"]],

    "ArgListTail": [[",", "Expr", "ArgListTail"],
                    [EPSILON]],

    # -----------------------------
    # I/O
    # -----------------------------
    "PrintTail": [["(", "PrintArgsOpt", ")"]],

    "PrintArgsOpt": [["PrintArgs"],
                     [EPSILON]],

    "PrintArgs": [["PrintItem", "PrintArgsTail"]],

    "PrintArgsTail": [[",", "PrintItem", "PrintArgsTail"],
                      [EPSILON]],

    # For LL(1), treat print arguments via Expr
    "PrintItem": [["Expr"]],

    # read(id);
    "ReadTail": [["(", "IDENT", ")"]],

    # -----------------------------
    # If / alt
    #   try $ expr $~ start ... stop
    #   alt start ... stop
    # -----------------------------
    "IfTail": [["$", "Expr", "$~", "Block", "ElseOpt"]],

    "ElseOpt": [["alt", "Block"],
                [EPSILON]],

    # -----------------------------
    # While
    #   check $ expr $~ start ... stop
    # -----------------------------
    "WhileTail": [["$", "Expr", "$~", "Block"]],

    # -----------------------------
    # For
    #   count $ value i:1 to 5; i++ $~ start ... stop
    # -----------------------------
    "ForTail": [["$", "ForHeader", "$~", "Block"]],

    "ForHeader": [["ForInit", "to", "Expr", ";", "IncDecSpec"]],

    "ForInit": [["ForDeclInit"],
                ["AssignSimple"]],

    # for-header declaration version: final/fixed/type ident [init]
    "ForDeclInit": [
        ["final", "Type", "VarDeclSingle"],
        ["fixed", "Type", "VarDeclSingle"],
        ["Type", "VarDeclSingle"],
    ],

    "VarDeclSingle": [["IDENT", "ArrayDimsOpt", "InitOpt"]],

    # for-header assignment version: id : expr
    "AssignSimple": [["IDENT", ":", "Expr"]],

    # inc/dec in for header:
    #   id ++
    #   id --
    #   id : id (+|-) INTEGER
    "IncDecSpec": [["IDENT", "IncDecSpecAfterIdent"]],

    "IncDecSpecAfterIdent": [
        ["+", "+"],
        ["-", "-"],
        [":", "IDENT", "AddOp", "INTEGER"],
    ],

    "AddOp": [["+"], ["-"]],

    # -----------------------------
    # Switch
    #   switch $ expr $~ start cases default stop
    # -----------------------------
    "SwitchTail": [["$", "Expr", "$~", "SwitchBlock"]],

    "SwitchBlock": [["start", "CaseList", "DefaultOpt", "stop"]],

    "CaseList": [["Case", "CaseList"],
                 [EPSILON]],

    # IMPORTANT: no BreakOpt here; exit/next are handled as normal Stmt
    "Case": [["case", "CaseConst", ":", "StmtList"]],

    "CaseConst": [["INTEGER"], ["FLOAT"], ["STRING"], ["LOGIC_LIT"]],

    "DefaultOpt": [
        ["default", ":", "StmtList"],
        [EPSILON],
    ],

    # -----------------------------
    # Return
    #   give expr ;
    # -----------------------------
    "ReturnTail": [["Expr"]],

    # -----------------------------
    # Expression grammar (LL(1))
    # precedence: OR < AND < REL < +,- < *,/,%, < ^ < unary
    # -----------------------------
    "Expr": [["OrExpr"]],

    "OrExpr": [["AndExpr", "OrExprTail"]],

    "OrExprTail": [["OR", "AndExpr", "OrExprTail"],
                   [EPSILON]],

    "AndExpr": [["RelExpr", "AndExprTail"]],

    "AndExprTail": [["AND", "RelExpr", "AndExprTail"],
                    [EPSILON]],

    "RelExpr": [["AddExpr", "RelExprTail"]],

    "RelExprTail": [["REL_OP", "AddExpr", "RelExprTail"],
                    [EPSILON]],

    "AddExpr": [["MulExpr", "AddExprTail"]],

    "AddExprTail": [["AddOp", "MulExpr", "AddExprTail"],
                    [EPSILON]],

    "MulExpr": [["PowExpr", "MulExprTail"]],

    "MulExprTail": [["MulOp", "PowExpr", "MulExprTail"],
                    [EPSILON]],

    "MulOp": [["*"], ["/"], ["%"]],

    "PowExpr": [["UnaryExpr", "PowExprTail"]],

    "PowExprTail": [["^", "UnaryExpr", "PowExprTail"],
                    [EPSILON]],

    "UnaryExpr": [
        ["-", "UnaryExpr"],
        ["!", "UnaryExpr"],
        ["Primary"],
    ],

    # Primary now supports:
    #   IDENT
    #   IDENT function call
    #   IDENT indexing
    #   function call returning value, then indexing
    "Primary": [
        ["IDENT", "PrimaryRest"],
        ["INTEGER"],
        ["FLOAT"],
        ["STRING"],
        ["LOGIC_LIT"],
        ["(", "Expr", ")"],
        ["$", "Expr", "$~"],         # $ ... $~ grouping like your language
    ],

    # After IDENT: optional function call, then optional indexing chain
    "PrimaryRest": [
        ["FuncCallTail", "PrimaryIndexSuffix"],
        ["PrimaryIndexSuffix"],
    ],

    # Indexing chain: [Expr] [Expr] ...
    "PrimaryIndexSuffix": [
        ["[", "Expr", "]", "PrimaryIndexSuffix"],
        [EPSILON],
    ],
}


# -----------------------------
# FIRST / FOLLOW computation
# -----------------------------
def compute_terminals_and_nonterminals(grammar: Dict[str, List[List[str]]]) -> Tuple[Set[str], Set[str]]:
    nonterminals = set(grammar.keys())
    terminals: Set[str] = set()
    for A, prods in grammar.items():
        for prod in prods:
            for sym in prod:
                if sym == EPSILON:
                    continue
                if sym not in nonterminals:
                    terminals.add(sym)
    terminals.add(EOF_SYM)
    return terminals, nonterminals


def first_of_sequence(seq: List[str],
                      first: Dict[str, Set[str]],
                      nonterminals: Set[str]) -> Set[str]:
    """FIRST of a sequence X1 X2 ... Xn."""
    result: Set[str] = set()
    if not seq:
        result.add(EPSILON)
        return result

    all_nullable = True
    for sym in seq:
        if sym == EPSILON:
            result.add(EPSILON)
            all_nullable = True
            break

        if sym in nonterminals:
            sym_first = first[sym]
            result |= (sym_first - {EPSILON})
            if EPSILON in sym_first:
                continue
            else:
                all_nullable = False
                break
        else:
            result.add(sym)
            all_nullable = False
            break

    if all_nullable:
        result.add(EPSILON)
    return result


def compute_first(grammar: Dict[str, List[List[str]]],
                  nonterminals: Set[str]) -> Dict[str, Set[str]]:
    first: Dict[str, Set[str]] = {A: set() for A in nonterminals}

    changed = True
    while changed:
        changed = False
        for A, prods in grammar.items():
            for prod in prods:
                if prod == [EPSILON]:
                    if EPSILON not in first[A]:
                        first[A].add(EPSILON)
                        changed = True
                    continue

                nullable_prefix = True
                for sym in prod:
                    if sym == EPSILON:
                        if EPSILON not in first[A]:
                            first[A].add(EPSILON)
                            changed = True
                        nullable_prefix = False
                        break

                    if sym in nonterminals:
                        before = len(first[A])
                        first[A] |= (first[sym] - {EPSILON})
                        if len(first[A]) != before:
                            changed = True

                        if EPSILON in first[sym]:
                            continue
                        else:
                            nullable_prefix = False
                            break
                    else:
                        if sym not in first[A]:
                            first[A].add(sym)
                            changed = True
                        nullable_prefix = False
                        break

                if nullable_prefix:
                    if EPSILON not in first[A]:
                        first[A].add(EPSILON)
                        changed = True
    return first


def compute_follow(grammar: Dict[str, List[List[str]]],
                   nonterminals: Set[str],
                   first: Dict[str, Set[str]],
                   start_symbol: str) -> Dict[str, Set[str]]:
    follow: Dict[str, Set[str]] = {A: set() for A in nonterminals}
    follow[start_symbol].add(EOF_SYM)

    changed = True
    while changed:
        changed = False
        for A, prods in grammar.items():
            for prod in prods:
                for i, B in enumerate(prod):
                    if B not in nonterminals:
                        continue

                    beta = prod[i + 1:]
                    if beta:
                        first_beta = first_of_sequence(beta, first, nonterminals)
                        before = len(follow[B])
                        follow[B] |= (first_beta - {EPSILON})
                        if len(follow[B]) != before:
                            changed = True

                        if EPSILON in first_beta:
                            before2 = len(follow[B])
                            follow[B] |= follow[A]
                            if len(follow[B]) != before2:
                                changed = True
                    else:
                        before3 = len(follow[B])
                        follow[B] |= follow[A]
                        if len(follow[B]) != before3:
                            changed = True

    return follow


# -----------------------------
# Token -> grammar terminal mapping
# -----------------------------
LEXEME_TERMINALS = {
    "import", "(", ")", ";",
    "value", "word", "text", "logic", "frac", "dfrac", "null",
    "main",
    "$", "$~", "$$~",
    "start", "stop",
    "final", "fixed",
    ",", "[", "]", ":",
    "print", "read",
    "try", "alt",
    "count", "check",
    "switch", "case", "default",
    "exit", "next",
    "to",
}


def token_to_symbol(tok: Token) -> str:
    """Map scanner token to grammar terminal symbol."""
    if tok.type == "EOF":
        return EOF_SYM

    # Keywords & punctuation by lexeme
    if tok.lexeme in LEXEME_TERMINALS:
        return tok.lexeme

    # Typed categories
    if tok.type == "IDENTIFIER":
        return "IDENT"
    if tok.type == "INTEGER":
        return "INTEGER"
    if tok.type == "FLOAT":
        return "FLOAT"
    if tok.type == "STRING_LITERAL":
        return "STRING"
    if tok.type == "LOGIC_LIT":
        return "LOGIC_LIT"

    if tok.type == "LOGIC_OP":
        # AND / OR
        return tok.lexeme

    if tok.type == "LOGIC_NOT":
        return "!"

    if tok.type == "ARITH_OP":
        # + - * / % ^
        return tok.lexeme

    if tok.type == "REL_OP":
        # ==, !:, <:, >:, <, >, =
        return "REL_OP"

    # Fallback: use lexeme; will likely cause parse error (which is fine)
    return tok.lexeme


# -----------------------------
# LL(1) Parser class
# -----------------------------
class LL1Parser:
    def __init__(self):
        self.grammar = GRAMMAR
        self.terminals, self.nonterminals = compute_terminals_and_nonterminals(self.grammar)
        self.start_symbol = "Program"

        self.first = compute_first(self.grammar, self.nonterminals)
        self.follow = compute_follow(self.grammar, self.nonterminals, self.first, self.start_symbol)
        self.parse_table = self._build_parse_table()

        # collect all syntax errors (like recursive parser)
        self.errors: List[str] = []

    def _build_parse_table(self) -> Dict[str, Dict[str, List[str]]]:
        table: Dict[str, Dict[str, List[str]]] = {A: {} for A in self.nonterminals}

        for A, prods in self.grammar.items():
            for prod in prods:
                first_alpha = first_of_sequence(prod, self.first, self.nonterminals)

                for a in (first_alpha - {EPSILON}):
                    if a in table[A]:
                        # LL(1) conflict (warning only)
                        existing = table[A][a]
                        print(f"WARNING: LL(1) conflict at M[{A}, {a}] "
                              f"between {existing} and {prod}")
                    else:
                        table[A][a] = prod

                if EPSILON in first_alpha:
                    for b in self.follow[A]:
                        if b in table[A]:
                            existing = table[A][b]
                            print(f"WARNING: LL(1) conflict at M[{A}, {b}] "
                                  f"between {existing} and {prod}")
                        else:
                            table[A][b] = [EPSILON]
        return table

    # -----------------------------
    # Pretty-print FIRST / FOLLOW
    # -----------------------------
    def print_first_follow(self) -> None:
        print("==== FIRST sets ====")
        for A in sorted(self.nonterminals):
            vals = ", ".join(sorted(self.first[A]))
            print(f"FIRST({A:15}) = {{ {vals} }}")
        print()

        print("==== FOLLOW sets ====")
        for A in sorted(self.nonterminals):
            vals = ", ".join(sorted(self.follow[A]))
            print(f"FOLLOW({A:14}) = {{ {vals} }}")
        print()

    # -----------------------------
    # LL(1) parse with panic-mode recovery
    # -----------------------------
    def parse_file(self, path: str) -> bool:
        """
        Table-driven LL(1) parse.
        - Does NOT stop at first error.
        - Uses simple panic-mode recovery so we can report many errors.
        """
        self.errors.clear()

        scanner.init_scanner(path)
        lookahead = scanner.get_next_token()

        stack: List[str] = [EOF_SYM, self.start_symbol]
        had_error = False

        # Similar sync points as recursive parser
        sync_lexemes = {";", "stop", "case", "default", "start"}

        while stack:
            top = stack[-1]
            sym = token_to_symbol(lookahead)

            if top == EPSILON:
                stack.pop()
                continue

            # Terminal
            if top not in self.nonterminals:
                if top == sym:
                    # consume token
                    stack.pop()
                    lookahead = scanner.get_next_token()
                else:
                    had_error = True
                    self._report_error(lookahead, f"expected terminal '{top}', got symbol '{sym}'")

                    # --- panic mode for terminal mismatch ---
                    if lookahead.type == "EOF":
                        # can't consume further tokens, just pop expected and break
                        stack.pop()
                        break

                    # If current lookahead is a sync token, assume the terminal was missing
                    if lookahead.lexeme in sync_lexemes or sym == EOF_SYM:
                        # drop the expected terminal, keep token
                        stack.pop()
                    else:
                        # otherwise drop the unexpected token and keep expecting the same terminal
                        lookahead = scanner.get_next_token()
                continue

            # Non-terminal
            row = self.parse_table.get(top, {})
            production = row.get(sym)

            if production is None:
                had_error = True
                expected = sorted(row.keys())
                self._report_error(
                    lookahead,
                    f"at non-terminal {top}, unexpected symbol '{sym}', expected one of {expected}"
                )

                # --- panic mode for non-terminal ---
                if lookahead.type == "EOF":
                    # can't go further; give up on this nonterminal
                    stack.pop()
                    break

                # if lookahead is in FOLLOW(top) or a sync lexeme, we skip this non-terminal
                if (sym in self.follow[top]) or (lookahead.lexeme in sync_lexemes) or (sym == EOF_SYM):
                    stack.pop()
                else:
                    # else: discard this bad token and try again with next
                    lookahead = scanner.get_next_token()
                continue

            # Normal table entry: expand production
            stack.pop()
            for s in reversed(production):
                if s != EPSILON:
                    stack.append(s)

            # If we've matched all stack symbols but still have tokens -> extra input
            # (handled after loop)

        # After stack is empty, we should be at EOF
        if lookahead.type != "EOF":
            had_error = True
            self._report_error(lookahead, "extra input after complete parse")

        return not had_error

    def _report_error(self, tok: Token, msg: str) -> None:
        if tok.type == "EOF":
            s = f"[EOF] Syntax error: {msg}"
        else:
            s = f"[Line {tok.line}] Syntax error at {tok.lexeme!r} / {tok.type}: {msg}"
        self.errors.append(s)


# -----------------------------
# Entry point
# -----------------------------
def main():
    if len(sys.argv) < 2:
        print("Usage: python trilex_ll1_parser.py <input_file.tri>")
        return

    path = sys.argv[1]
    parser = LL1Parser()

    # Print FIRST / FOLLOW sets once
    parser.print_first_follow()

    print("==== LL(1) table-driven parse ====")
    ok = parser.parse_file(path)

    if parser.errors:
        print("Parse (LL(1)): SUCCESS WITH ERRORS")
    elif ok:
        print("Parse (LL(1)): SUCCESS")
    else:
        print("Parse (LL(1)): FAILED")

    if parser.errors:
        print("\nLL(1) syntax errors:")
        for e in parser.errors:
            print(" -", e)

    # ---------------------------------------------
    # Build AST exactly like recursive-descent parser
    # ---------------------------------------------
    print("\n==== AST (recursive-descent semantics, same shape as trilex_parser) ====")

    # Re-initialize scanner for second pass
    scanner.init_scanner(path)

    try:
        from trilex_parser import Parser as RDParser, ParserError, node
    except ImportError:
        print("NOTE: trilex_parser.py not found in the same directory.")
        print("Cannot build AST. Make sure trilex_parser.py is present.")
        return

    rd = RDParser()
    try:
        ast = rd.parse_program()
    except ParserError as e:
        rd.errors.append(str(e))
        ast = node("Program", imports=[], functions=[], mains=[])

    import json
    print(json.dumps(ast, indent=2))

    if rd.errors:
        print("\nSyntax errors (recursive-descent parser):")
        for e in rd.errors:
            print(" -", e)


if __name__ == "__main__":
    main()
