# trilex_parser.py
import sys
from typing import List, Optional, Dict, Any

import trilex_scanner as scanner

Token = scanner.Token

# --------------------
# Errors
# --------------------
class ParserError(Exception):
    pass


def synerr(tok: Optional[Token], msg: str) -> ParserError:
    if tok is None:
        return ParserError(f"[EOF] {msg}")
    return ParserError(f"[Line {tok.line}] {msg} (got {tok.lexeme!r} / {tok.type})")


# --------------------
# AST helper
# --------------------
def node(tag: str, **kwargs) -> dict:
    d = {"_": tag}
    d.update(kwargs)
    return d


# --------------------
# Parser
# --------------------
class Parser:
    def __init__(self):
        # internal token buffer, filled lazily from scanner.get_next_token()
        self.toks: List[Token] = []
        self.i = 0
        self.errors: List[str] = []
        self.mains: List[dict] = []  # collect every main parsed
        self._eof_reached = False

        # --------------------
        # Semantic analysis state (scopes)
        # --------------------
        # Each scope: {"label": str, "symbols": {name: sym}}
        # sym: {"kind": "var"/"const"/"array"/"func"/"param", "type": str, "line": int, "attr": Optional[str], "dims": int}
        self.scopes: List[Dict[str, Any]] = []
        self._push_scope("global", Token(1, "<global>", "SCOPE"))

    # --------------------
    # Semantic helpers
    # --------------------
    def semerr(self, tok: Optional[Token], msg: str) -> None:
        if tok is None:
            self.errors.append(f"[Semantic] {msg}")
        else:
            self.errors.append(f"[Line {tok.line}] Semantic error: {msg}")

    def _push_scope(self, label: str, tok: Optional[Token]) -> None:
        self.scopes.append({"label": label, "symbols": {}, "start_line": (tok.line if tok else -1)})

    def _pop_scope(self) -> None:
        if len(self.scopes) > 1:  # never pop global
            self.scopes.pop()

    def _current_scope(self) -> Dict[str, Any]:
        return self.scopes[-1]

    def _resolve(self, name: str) -> Optional[Dict[str, Any]]:
        # Search from innermost scope to outermost scope
        for scope in reversed(self.scopes):
            syms = scope["symbols"]
            if name in syms:
                return syms[name]
        return None

    def _declare(self, tok: Token, kind: str, typ: str, attr: Optional[str] = None, dims: int = 0) -> None:
        """Declare a symbol in the current (innermost) scope."""
        name = tok.lexeme
        scope = self._current_scope()["symbols"]
        if name in scope:
            prev = scope[name]
            self.semerr(tok, f"redefinition of '{name}' in the same scope (previously declared at line {prev['line']}).")
            return
        scope[name] = {"kind": kind, "type": typ, "attr": attr, "dims": dims, "line": tok.line}

    def _use(self, tok: Token, *, must_kind: Optional[str] = None, context: str = "use") -> Optional[Dict[str, Any]]:
        """Use a symbol: must exist in accessible scope; optionally must be of a given kind."""
        name = tok.lexeme
        sym = self._resolve(name)
        if sym is None:
            self.semerr(tok, f"'{name}' {context} before declaration (not declared in any accessible scope).")
            return None
        if must_kind and sym["kind"] != must_kind:
            self.semerr(tok, f"'{name}' used as {must_kind}, but it is declared as {sym['kind']} (declared at line {sym['line']}).")
        return sym

    def _require_function(self, name: str, tok_for_line: Optional[Token]) -> None:
        """For expression-postfix calls: ensure the already-used identifier is a function if it exists."""
        sym = self._resolve(name)
        if sym is None:
            return
        if sym["kind"] != "func":
            self.semerr(tok_for_line, f"'{name}' is not a function (declared as {sym['kind']} at line {sym['line']}).")

    # --------------------
    # NEW: Type checking helpers
    # --------------------
    def _lit_kind_to_type(self, lit_kind: str) -> Optional[str]:
        # Map scanner literal token types to language types
        if lit_kind == "INTEGER":
            return "value"
        if lit_kind == "FLOAT":
            return "frac"
        if lit_kind == "STRING_LITERAL":
            return "text"
        if lit_kind == "LOGIC_LIT":
            return "logic"
        return None

    def _is_numeric(self, t: str) -> bool:
        return t in {"value", "frac", "dfrac"}

    def _unify_numeric(self, a: str, b: str) -> Optional[str]:
        # numeric result type (simple widening)
        order = {"value": 0, "frac": 1, "dfrac": 2}
        if a not in order or b not in order:
            return None
        return a if order[a] >= order[b] else b

    def _types_compatible(self, dest: str, src: str) -> bool:
        # same type is always ok
        if dest == src:
            return True

        # allow numeric widening: value -> frac -> dfrac
        if self._is_numeric(dest) and self._is_numeric(src):
            order = {"value": 0, "frac": 1, "dfrac": 2}
            return order[src] <= order[dest]

        # allow word/text as same “string family”
        if dest in {"text", "word"} and src in {"text", "word"}:
            return True

        return False

    def _infer_expr_type(self, expr_node: dict) -> Optional[str]:
        """
        Try to infer the type of an expression AST node.
        Returns language type string (value/frac/dfrac/text/word/logic) or None if unknown.
        """
        if not isinstance(expr_node, dict) or "_" not in expr_node:
            return None

        tag = expr_node.get("_")

        if tag == "Lit":
            return self._lit_kind_to_type(expr_node.get("kind", ""))

        if tag == "Id":
            sym = self._resolve(expr_node.get("name", ""))
            return sym["type"] if sym else None

        if tag == "Call":
            sym = self._resolve(expr_node.get("name", ""))
            # function symbol "type" stores return type in our table
            return sym["type"] if sym else None

        if tag == "Index":
            # array indexing returns element type (same as array's stored type)
            base_t = self._infer_expr_type(expr_node.get("base"))
            return base_t

        if tag == "Unary":
            op = expr_node.get("op")
            rhs_t = self._infer_expr_type(expr_node.get("expr"))
            if op == "-":
                # numeric unary
                return rhs_t if (rhs_t and self._is_numeric(rhs_t)) else None
            if op == "!":
                return "logic"
            return None

        if tag == "Binary":
            op = expr_node.get("op")
            lt = self._infer_expr_type(expr_node.get("left"))
            rt = self._infer_expr_type(expr_node.get("right"))

            # logical operators
            if op in {"AND", "OR"}:
                return "logic"

            # relational operators -> logic
            if op in {"<", ">", "==", "<:", ">:", "!:"}:
                return "logic"

            # arithmetic operators -> numeric
            if op in {"+", "-", "*", "/", "%", "^"}:
                if lt and rt and self._is_numeric(lt) and self._is_numeric(rt):
                    return self._unify_numeric(lt, rt)
                return None

        # array init nodes etc. -> we don't infer here
        return None

    def _check_decl_init_type(self, varnode: dict, declared_type: str) -> None:
        """If declaration has init (like value y : 1), ensure RHS type is compatible with declared type."""
        if not isinstance(varnode, dict):
            return
        if "init" not in varnode:
            return

        init = varnode.get("init")
        if not isinstance(init, dict):
            return

        # Skip complex array init type-checking here (only size checks already exist)
        if init.get("_") in {"ArrayInit", "Array2DInit"}:
            return

        rhs_t = self._infer_expr_type(init)
        if rhs_t is None:
            return

        name = varnode.get("id", "<var>")
        tok = Token(varnode.get("line", 1), name, "IDENTIFIER")
        if not self._types_compatible(declared_type, rhs_t):
            self.semerr(tok, f"type mismatch in initialization of '{name}': declared as '{declared_type}' but got '{rhs_t}'.")

    def _check_assignment_type(self, target_tok: Token, target_sym: Dict[str, Any], expr_node: dict) -> None:
        """Check assignment type rules: LHS declared type must accept RHS inferred type."""
        lhs_type = target_sym.get("type")
        if not lhs_type:
            return

        rhs_t = self._infer_expr_type(expr_node)
        if rhs_t is None:
            return  # unknown expression type; skip

        if not self._types_compatible(lhs_type, rhs_t):
            self.semerr(
                target_tok,
                f"type mismatch: '{target_tok.lexeme}' is '{lhs_type}' but assigned '{rhs_t}'."
            )

    # --------------------
    # Array initializer semantic checks
    # --------------------
    def _eval_const_int(self, expr_node: dict) -> Optional[int]:
        """
        Best-effort constant integer evaluator for simple dimension checks.
        Supports:
          - Lit INTEGER
          - Unary '-' on integer
          - Binary + - * / % ^ between constant ints (integer-only; / is integer division if exact, else None)
        If not confidently constant, returns None.
        """
        if not isinstance(expr_node, dict) or "_" not in expr_node:
            return None

        tag = expr_node.get("_")
        if tag == "Lit":
            if expr_node.get("kind") == "INTEGER":
                try:
                    return int(expr_node.get("value"))
                except Exception:
                    return None
            return None

        if tag == "Unary":
            op = expr_node.get("op")
            v = self._eval_const_int(expr_node.get("expr"))
            if v is None:
                return None
            if op == "-":
                return -v
            return None

        if tag == "Binary":
            op = expr_node.get("op")
            a = self._eval_const_int(expr_node.get("left"))
            b = self._eval_const_int(expr_node.get("right"))
            if a is None or b is None:
                return None
            try:
                if op == "+":
                    return a + b
                if op == "-":
                    return a - b
                if op == "*":
                    return a * b
                if op == "%":
                    return a % b
                if op == "^":
                    return a ** b
                if op == "/":
                    if b == 0:
                        return None
                    if a % b != 0:
                        return None
                    return a // b
            except Exception:
                return None
            return None

        return None

    def _count_1d_init_elems(self, init_node: dict) -> Optional[int]:
        if not isinstance(init_node, dict):
            return None
        if init_node.get("_") != "ArrayInit":
            return None
        elems = init_node.get("elements", [])
        if isinstance(elems, list):
            return len(elems)
        return None

    def _count_2d_init_rows_cols(self, init_node: dict) -> Optional[tuple]:
        if not isinstance(init_node, dict):
            return None
        if init_node.get("_") != "Array2DInit":
            return None
        rows = init_node.get("rows", [])
        if not isinstance(rows, list):
            return None
        row_count = len(rows)
        col_counts = []
        for r in rows:
            if isinstance(r, list):
                col_counts.append(len(r))
            else:
                return None
        return (row_count, col_counts)

    def _semantic_check_array_init_vs_dims(self, varnode: dict) -> None:
        """
        If var has dims and init is ArrayInit/Array2DInit and dims are constant integers,
        enforce:
          - 1D: init_count <= dim0
          - 2D: row_count <= dim0 AND for each row, col_count <= dim1
        If dims are not constant, we skip this semantic rule.
        """
        if not isinstance(varnode, dict):
            return
        dims = varnode.get("dims") or []
        init = varnode.get("init")
        if not dims or init is None:
            return

        if len(dims) not in (1, 2):
            return

        d0 = self._eval_const_int(dims[0]) if len(dims) >= 1 else None
        d1 = self._eval_const_int(dims[1]) if len(dims) == 2 else None

        if d0 is None or d0 < 0:
            return
        if len(dims) == 2 and (d1 is None or d1 < 0):
            return

        if init.get("_") == "ArrayInit" and len(dims) == 1:
            cnt = self._count_1d_init_elems(init)
            if cnt is not None and cnt > d0:
                tok = Token(varnode.get("line", 1), varnode.get("id", "<array>"), "IDENTIFIER")
                self.semerr(tok, f"too many initializers for array '{varnode.get('id')}' (declared size {d0}, got {cnt}).")
            return

        if init.get("_") == "Array2DInit" and len(dims) == 2:
            res = self._count_2d_init_rows_cols(init)
            if res is None:
                return
            row_count, col_counts = res
            tok = Token(varnode.get("line", 1), varnode.get("id", "<array>"), "IDENTIFIER")

            if row_count > d0:
                self.semerr(tok, f"too many rows in initializer for array '{varnode.get('id')}' (declared rows {d0}, got {row_count}).")

            for idx, cc in enumerate(col_counts, start=1):
                if cc > d1:
                    self.semerr(tok, f"too many columns in row {idx} initializer for array '{varnode.get('id')}' (declared cols {d1}, got {cc}).")
            return

        return

    # --- internal: ensure we have tokens up to index j ---
    def _ensure(self, j: int) -> None:
        if j < 0:
            return
        while len(self.toks) <= j and not self._eof_reached:
            tok = scanner.get_next_token()
            if tok.type == "EOF":
                self._eof_reached = True
            self.toks.append(tok)

    # --- basic helpers ---
    def peek(self, k=0) -> Optional[Token]:
        j = self.i + k
        if j < 0:
            return None
        self._ensure(j)
        if 0 <= j < len(self.toks):
            t = self.toks[j]
            if t.type == "EOF":
                return None
            return t
        return None

    def at_end(self) -> bool:
        return self.peek() is None

    def match_type(self, typ: str) -> Optional[Token]:
        t = self.peek()
        if t and t.type == typ:
            self.i += 1
            return t
        return None

    def match_lex(self, lex: str) -> Optional[Token]:
        t = self.peek()
        if t and t.lexeme == lex:
            self.i += 1
            return t
        return None

    def expect_type(self, typ: str, msg="expected token") -> Token:
        t = self.peek()
        if not t or t.type != typ:
            raise synerr(t, msg + f" <{typ}>")
        self.i += 1
        return t

    def expect_lex(self, lex: str, msg="expected") -> Token:
        t = self.peek()
        if not t or t.lexeme != lex:
            raise synerr(t, msg + f" '{lex}'")
        self.i += 1
        return t

    # ---- unified "$~" closers ----
    def expect_end(self, msg: str) -> None:
        if self.match_lex("$~"):
            return
        raise synerr(self.peek(), msg)

    def try_expect_end(self, msg: str) -> bool:
        try:
            self.expect_lex("$~", msg)
            return True
        except ParserError as e:
            self.errors.append(str(e))
            return self._recover_until("$~", also_stop_at={"stop", "case", "default", "start"})

    # --- error recovery ---
    def synchronize(self):
        sync_lex = {";", "stop", "case", "default", "start"}
        while not self.at_end():
            t = self.peek()
            if t.lexeme in sync_lex:
                if t.lexeme == ";":
                    self.i += 1
                return
            self.i += 1

    def _recover_until(self, wanted: str, also_stop_at: set = None) -> bool:
        if also_stop_at is None:
            also_stop_at = set()

        depth = 0
        while not self.at_end():
            t = self.peek()

            if wanted == "stop":
                if t.lexeme == "start":
                    depth += 1
                    self.i += 1
                    continue
                if t.lexeme == "stop":
                    self.i += 1
                    if depth == 0:
                        return True
                    depth -= 1
                    continue
                if t.lexeme in also_stop_at:
                    return False
                self.i += 1
                continue

            if t.lexeme == wanted:
                self.i += 1
                return True
            if t.lexeme in also_stop_at:
                return False
            self.i += 1

        return False

    # --------------------
    # Program (top-level)
    # --------------------
    def parse_program(self) -> dict:
        imports = []
        functions = []

        while not self.at_end():
            t = self.peek()
            if not t:
                break

            try:
                if self._is_import_stmt():
                    imports.append(self.parse_import())
                    continue

                if (
                    t.type == "KEYWORD"
                    and t.lexeme in {"value", "null"}
                    and self.peek(1)
                    and self.peek(1).lexeme == "main"
                ):
                    m = self.parse_main_func_safe()
                    if m is not None:
                        self.mains.append(m)
                    continue

                if (
                    t.type == "KEYWORD"
                    and t.lexeme in {"value", "word", "text", "logic", "frac", "dfrac", "null"}
                ):
                    if self.peek(1) and self.peek(1).type == "IDENTIFIER":
                        functions.append(self.parse_function_decl())
                        continue
                    else:
                        raise synerr(self.peek(1), "expected function name or 'main' after return type")

                raise synerr(t, "unexpected token at top-level")
            except ParserError as e:
                self.errors.append(str(e))
                self.synchronize()
                while self.match_lex("stop"):
                    pass
                if self.match_lex("start"):
                    self._skip_block()

        if not self.mains:
            self.errors.append("No 'main' function found (expected 'value main ...' or 'null main ...').")

        return node("Program", imports=imports, functions=functions, mains=self.mains)

    def _is_import_stmt(self) -> bool:
        t0, t1 = self.peek(), self.peek(1)
        return (t0 and t0.lexeme == "import") and (t1 and t1.lexeme == "(")

    def parse_import(self) -> dict:
        self.expect_lex("import", "expected 'import'")
        self.expect_lex("(", "expected '(' after import")
        s = self.expect_type("STRING_LITERAL", "expected string literal").lexeme
        self.expect_lex(")", "expected ')'")
        self.expect_lex(";", "expected ';' after import")
        return node("Import", lib=s)

    # --------------------
    # Main (robust)
    # --------------------
    def parse_main_func_safe(self) -> Optional[dict]:
        try:
            mtok = self.expect_type("KEYWORD", "expected 'value' or 'null' for main")
            if mtok.lexeme not in {"value", "null"}:
                raise synerr(mtok, "main must be declared as 'value' or 'null'")
            self.expect_lex("main", "expected 'main'")
            self.expect_lex("start", "expected 'start'")

            self._push_scope("main", mtok)
            try:
                body = self.parse_statement_list()
                try:
                    self.expect_lex("stop", "expected 'stop' to end main")
                except ParserError as e:
                    self.errors.append(str(e))
                    self._recover_until("stop", also_stop_at={"case", "default"})
            finally:
                self._pop_scope()

            return node("Main", rettype=mtok.lexeme, body=body)
        except ParserError as e:
            self.errors.append(str(e))
            self._recover_until("stop")
            return node("Main", rettype="unknown", body=[])

    # --------------------
    # Statement list
    # --------------------
    def parse_statement_list(self) -> List[dict]:
        items = []
        while True:
            t = self.peek()
            if t is None:
                break
            if t.lexeme in {"stop", "case", "default"}:
                break

            try:
                st = self.try_parse_statement()
                if st is None:
                    raise synerr(self.peek(), "unexpected token (not a valid statement)")
                items.append(st)
            except ParserError as e:
                self.errors.append(str(e))
                self.synchronize()
                if self.match_lex("start"):
                    self._skip_block()
        return items

    # --------------------
    # Statements
    # --------------------
    def try_parse_statement(self) -> Optional[dict]:
        t = self.peek()
        if not t:
            return None

        # Disallow function decls inside blocks
        if (
            t.type == "KEYWORD"
            and t.lexeme in {"value", "word", "text", "logic", "frac", "dfrac", "null"}
            and self.peek(1) and self.peek(1).type == "IDENTIFIER"
            and self.peek(2) and self.peek(2).lexeme in {"$", "$$~"}
        ):
            raise synerr(t, "function declarations are only allowed at top-level (not inside main/if/loops/switch)")

        if t.lexeme in {"final", "fixed", "value", "word", "text", "logic", "frac", "dfrac"}:
            st = self.parse_decl_or_di()
            self.expect_lex(";", "expected ';' after declaration")
            return st

        if t.type == "IDENTIFIER" and self.peek(1) and self.peek(1).lexeme == ":":
            st = self.parse_assignment()
            self.expect_lex(";", "expected ';' after assignment")
            return st

        if t.lexeme == "print":
            st = self.parse_print()
            self.expect_lex(";", "expected ';' after print")
            return st
        if t.lexeme == "read":
            st = self.parse_input()
            self.expect_lex(";", "expected ';' after read")
            return st

        if t.lexeme == "try":
            return self.parse_if_stmt()

        if t.lexeme == "check":
            return self.parse_check_while()
        if t.lexeme == "count":
            return self.parse_count_for()

        if t.lexeme == "switch":
            return self.parse_switch()

        if t.lexeme == "give":
            n = self.parse_return()
            self.expect_lex(";", "expected ';' after return")
            return n

        if t.type == "IDENTIFIER" and self.peek(1) and self.peek(1).lexeme in {"$$~", "$"}:
            n = self.parse_function_call()
            self.expect_lex(";", "expected ';' after function call")
            return n

        if t.lexeme in {"exit", "next"}:
            lex = t.lexeme
            self.i += 1
            self.expect_lex(";", f"expected ';' after {lex}")
            return node(lex.capitalize())

        if (
            t.type == "IDENTIFIER"
            and self.peek(1)
            and self.peek(1).type == "ARITH_OP"
            and self.peek(1).lexeme in {"+", "-"}
            and self.peek(2)
            and self.peek(2).type == "ARITH_OP"
            and self.peek(2).lexeme == self.peek(1).lexeme
        ):
            n = self.parse_incr_decr()
            self.expect_lex(";", "expected ';' after inc/dec")
            return n

        return None

    # --------------------
    # Decls / DI
    # --------------------
    def parse_decl_or_di(self) -> dict:
        attr = None
        if self.peek().lexeme in {"final", "fixed"}:
            attr = self.peek().lexeme
            self.i += 1
        typ_tok = self.expect_type("KEYWORD", "expected a type")
        typ = typ_tok.lexeme
        if typ not in {"value", "word", "text", "logic", "frac", "dfrac"}:
            raise synerr(self.peek(-1), "invalid type (allowed: value/word/text/logic/frac/dfrac)")

        items = []

        first = self.parse_id_or_array(allow_init=True)
        items.append(first)

        # declare in symbol table
        self._sem_declare_var_from_node(first, typ=typ, attr=attr)

        # NEW: type-check init (value y : 1, etc.)
        self._check_decl_init_type(first, declared_type=typ)

        # array init size checks
        self._semantic_check_array_init_vs_dims(first)

        while self.match_lex(","):
            it = self.parse_id_or_array(allow_init=True)
            items.append(it)
            self._sem_declare_var_from_node(it, typ=typ, attr=attr)

            # NEW: type-check init for each item
            self._check_decl_init_type(it, declared_type=typ)

            self._semantic_check_array_init_vs_dims(it)

        is_di = any("init" in it for it in items)
        return node("DI" if is_di else "Decl", attr=attr, type=typ, items=items)

    def _sem_declare_var_from_node(self, varnode: dict, typ: str, attr: Optional[str]) -> None:
        """Declare variable/const/array based on parsed Var node."""
        name = varnode.get("id")
        line = varnode.get("line", 1)
        if not name:
            return
        dims = varnode.get("dims") or []
        kind = "array" if len(dims) > 0 else ("const" if attr in {"final", "fixed"} else "var")
        tok = Token(line, name, "IDENTIFIER")
        self._declare(tok, kind=kind, typ=typ, attr=attr, dims=len(dims))

    def parse_id_or_array(self, allow_init: bool) -> dict:
        ident_tok = self.expect_type("IDENTIFIER", "expected identifier")
        ident = ident_tok.lexeme

        dims = []
        while self.match_lex("["):
            expr = self.parse_expr()
            self.expect_lex("]", "expected ']'")
            dims.append(expr)

        init = None
        if allow_init and self.match_lex(":"):
            if self.match_lex("["):
                init = self.parse_array_initializer()
            else:
                init = self.parse_init_value()
        return node("Var", id=ident, dims=dims, line=ident_tok.line, **({"init": init} if init is not None else {}))

    def parse_array_initializer(self) -> dict:
        if self.match_lex("["):
            rows = [self.parse_array_elements()]
            self.expect_lex("]", "expected ']' after row")
            while self.match_lex(","):
                self.expect_lex("[", "expected '[' to start row")
                rows.append(self.parse_array_elements())
                self.expect_lex("]", "expected ']' after row")
            self.expect_lex("]", "expected ']' after 2D init")
            return node("Array2DInit", rows=rows)
        else:
            first = self.parse_expr()
            items = [first]
            while self.match_lex(","):
                items.append(self.parse_expr())
            self.expect_lex("]", "expected ']' after array init")
            return node("ArrayInit", elements=items)

    def parse_array_elements(self) -> List[dict]:
        items = [self.parse_expr()]
        while self.match_lex(","):
            items.append(self.parse_expr())
        return items

    def parse_init_value(self) -> dict:
        t = self.peek()
        if t and t.type in {"STRING_LITERAL", "LOGIC_LIT"}:
            self.i += 1
            return node("Lit", value=t.lexeme, kind=t.type)
        return self.parse_expr()

    # --------------------
    # Assignment
    # --------------------
    def parse_assignment(self) -> dict:
        tok = self.expect_type("IDENTIFIER", "expected identifier")
        name = tok.lexeme

        # semantic: assignment target must be declared
        sym = self._use(tok, context="used as assignment target")

        self.expect_lex(":", "expected ':' for assignment")
        expr = self.parse_expr()

        # NEW: type check assignment
        if sym is not None:
            self._check_assignment_type(tok, sym, expr)

        return node("Assign", id=name, expr=expr)

    # --------------------
    # I/O
    # --------------------
    def parse_print(self) -> dict:
        self.expect_lex("print", "expected 'print'")
        self.expect_lex("(", "expected '('")
        items = [self.parse_print_item()]
        while self.match_lex(","):
            items.append(self.parse_print_item())
        self.expect_lex(")", "expected ')'")
        return node("Print", items=items)

    def parse_print_item(self) -> dict:
        t = self.peek()
        if t and t.type == "STRING_LITERAL":
            self.i += 1
            return node("Lit", value=t.lexeme, kind="STRING_LITERAL")
        return self.parse_expr()

    def parse_input(self) -> dict:
        self.expect_lex("read", "expected 'read'")
        self.expect_lex("(", "expected '('")
        tok = self.expect_type("IDENTIFIER", "expected identifier")
        ident = tok.lexeme
        self._use(tok, context="used as read target")
        self.expect_lex(")", "expected ')'")
        return node("Read", id=ident)

    # --------------------
    # If / Alt
    # --------------------
    def parse_if_stmt(self) -> dict:
        self.expect_lex("try", "expected 'try'")
        self.expect_lex("$", "expected '$' to start condition")
        cond = self.parse_expr(allow_group=False)
        if not self.try_expect_end("expected '$~' after condition"):
            pass

        then_started = self._try_expect_lex("start", "expected 'start'")
        if then_started:
            self._push_scope("if-then", self.peek(-1))
        try:
            then_body = self.parse_statement_list()
            if not self._try_expect_lex("stop", "expected 'stop'"):
                self._recover_until("stop")
        finally:
            if then_started:
                self._pop_scope()

        else_body = None
        if self.match_lex("alt"):
            else_started = self._try_expect_lex("start", "expected 'start'")
            if else_started:
                self._push_scope("if-else", self.peek(-1))
            try:
                else_body = self.parse_statement_list()
                if not self._try_expect_lex("stop", "expected 'stop'"):
                    self._recover_until("stop")
            finally:
                if else_started:
                    self._pop_scope()

        return node("If", cond=cond, then=then_body, otherwise=else_body)

    def _try_expect_lex(self, lexeme: str, msg: str) -> bool:
        try:
            self.expect_lex(lexeme, msg)
            return True
        except ParserError as e:
            self.errors.append(str(e))
            found = self._recover_until(lexeme, also_stop_at={"stop", "case", "default", "start"})
            return found

    # --------------------
    # Loops
    # --------------------
    def parse_check_while(self) -> dict:
        self.expect_lex("check", "expected 'check'")
        self.expect_lex("$", "expected '$' to start while condition")
        try:
            cond = self.parse_expr(allow_group=False)
        except ParserError as e:
            self.errors.append(str(e))
            cond = node("Error")
        if not self.try_expect_end("expected '$~' after condition"):
            pass
        started = self._try_expect_lex("start", "expected 'start'")
        if started:
            self._push_scope("while", self.peek(-1))
        try:
            body = self.parse_statement_list()
            if not self._try_expect_lex("stop", "expected 'stop'"):
                self._recover_until("stop")
        finally:
            if started:
                self._pop_scope()
        return node("While", cond=cond, body=body)

    def parse_count_for(self) -> dict:
        self.expect_lex("count", "expected 'count'")
        self.expect_lex("$", "expected '$' to start for header")

        self._push_scope("for", self.peek(-1))
        try:
            header = self._parse_for_header_inside()
            if not self.try_expect_end("expected '$~' to end for header"):
                pass
            if not self._try_expect_lex("start", "expected 'start'"):
                pass
            body = self.parse_statement_list()
            if not self._try_expect_lex("stop", "expected 'stop'"):
                self._recover_until("stop")
            return node("For", **header, body=body)
        finally:
            self._pop_scope()

    def _parse_for_header_inside(self) -> dict:
        if self.peek() and self.peek().lexeme in {"final", "fixed", "value", "word", "text", "logic", "frac", "dfrac"}:
            init = self.parse_decl_or_di()
        else:
            init = self.parse_assignment()
        self.expect_lex("to", "expected 'to' in for header")
        limit = self.parse_expr(allow_group=False)
        self.expect_lex(";", "expected ';' after limit in for header")
        inc = self.parse_incdec_for()
        return {"init": init, "limit": limit, "inc": inc}

    # --------------------
    # Switch
    # --------------------
    def parse_switch(self) -> dict:
        self.expect_lex("switch", "expected 'switch'")
        self.expect_lex("$", "expected '$'")
        expr = self.parse_expr(allow_group=False)
        if not self.try_expect_end("expected '$~'"):
            pass
        started = self._try_expect_lex("start", "expected 'start'")
        if started:
            self._push_scope("switch", self.peek(-1))
        try:
            cases = []
            while self.peek() and self.peek().lexeme == "case":
                try:
                    cases.append(self.parse_case())
                except ParserError as e:
                    self.errors.append(str(e))
                    self.synchronize()
            default = None
            if self.match_lex("default"):
                self.expect_lex(":", "expected ':' after default")
                default = self.parse_statement_list()
            if not self._try_expect_lex("stop", "expected 'stop'"):
                self._recover_until("stop")
            return node("Switch", expr=expr, cases=cases, default=default)
        finally:
            if started:
                self._pop_scope()

    def parse_case(self) -> dict:
        self.expect_lex("case", "expected 'case'")
        const = self.parse_case_const()
        self.expect_lex(":", "expected ':' after case value")
        body = self.parse_statement_list()
        flow = None
        if self.match_lex("exit"):
            self.expect_lex(";", "expected ';' after exit'")
            flow = "exit"
        elif self.match_lex("next"):
            self.expect_lex(";", "expected ';' after next'")
            flow = "next"
        return node("Case", const=const, body=body, flow=flow)

    def parse_case_const(self) -> dict:
        t = self.peek()
        if t and t.type in {"INTEGER", "FLOAT", "STRING_LITERAL", "LOGIC_LIT"}:
            self.i += 1
            return node("Lit", value=t.lexeme, kind=t.type)
        raise synerr(t, "expected case constant")

    # --------------------
    # Functions (top-level only via parse_program)
    # --------------------
    def parse_function_decl(self) -> dict:
        rettype_tok = self.expect_type("KEYWORD", "expected return type")
        rettype = rettype_tok.lexeme
        if rettype not in {"value", "word", "text", "logic", "frac", "dfrac", "null"}:
            raise synerr(self.peek(-1), "invalid function return type")
        name_tok = self.expect_type("IDENTIFIER", "expected function name")
        name = name_tok.lexeme

        self._declare(name_tok, kind="func", typ=rettype)

        self._push_scope(f"func {name}", name_tok)
        try:
            params = []
            if self.match_lex("$$~"):
                pass
            else:
                self.expect_lex("$", "expected '$' to start params")
                p = self.parse_param()
                params.append(p)
                self._declare(Token(p.get("line", name_tok.line), p["name"], "IDENTIFIER"), kind="param", typ=p["type"])
                while self.match_lex(","):
                    p = self.parse_param()
                    params.append(p)
                    self._declare(Token(p.get("line", name_tok.line), p["name"], "IDENTIFIER"), kind="param", typ=p["type"])
                self.expect_end("expected '$~' after params")

            self.expect_lex("start", "expected 'start'")
            body = self.parse_statement_list()
            if not self._try_expect_lex("stop", "expected 'stop'"):
                self._recover_until("stop")
            return node("FuncDecl", rettype=rettype, name=name, params=params, body=body)
        finally:
            self._pop_scope()

    def parse_param(self) -> dict:
        typ_tok = self.expect_type("KEYWORD", "expected param type")
        typ = typ_tok.lexeme
        if typ not in {"value", "word", "text", "logic", "frac", "dfrac"}:
            raise synerr(self.peek(-1), "invalid param type")
        name_tok = self.expect_type("IDENTIFIER", "expected param name")
        name = name_tok.lexeme
        return node("Param", type=typ, name=name, line=name_tok.line)

    def parse_function_call(self) -> dict:
        tok = self.expect_type("IDENTIFIER", "expected function name")
        fname = tok.lexeme

        self._use(tok, must_kind="func", context="used as function call")

        args = []
        if self.match_lex("$$~"):
            pass
        else:
            self.expect_lex("$", "expected '$'")
            args.append(self.parse_expr())
            while self.match_lex(","):
                args.append(self.parse_expr())
            self.expect_end("expected '$~'")
        return node("Call", name=fname, args=args)

    # --------------------
    # Return / IncDec
    # --------------------
    def parse_return(self) -> dict:
        self.expect_lex("give", "expected 'give'")
        expr = self.parse_expr()
        return node("Return", expr=expr)

    def parse_incr_decr(self) -> dict:
        tok = self.expect_type("IDENTIFIER", "expected identifier")
        name = tok.lexeme

        self._use(tok, context="used as inc/dec target")

        op1 = self.expect_type("ARITH_OP", "expected '+' or '-'").lexeme
        op2 = self.expect_type("ARITH_OP", "expected second '+' or '-'").lexeme
        if op1 == "+" and op2 == "+":
            return node("Inc", id=name)
        if op1 == "-" and op2 == "-":
            return node("Dec", id=name)
        raise synerr(self.peek(-1), "expected ++ or --")

    def parse_incdec_for(self) -> dict:
        tok = self.expect_type("IDENTIFIER", "expected identifier")
        name = tok.lexeme

        self._use(tok, context="used in for increment")

        if self.match_lex("+"):
            self.expect_lex("+", "expected '++'")
            return node("Inc", id=name)
        if self.match_lex("-"):
            self.expect_lex("-", "expected '--'")
            return node("Dec", id=name)
        self.expect_lex(":", "expected ':' in for inc/dec")
        rhs_tok = self.expect_type("IDENTIFIER", "expected identifier")

        self._use(rhs_tok, context="used as rhs in for increment")

        op = self.expect_type("ARITH_OP", "expected '+' or '-'").lexeme
        if op not in {"+", "-"}:
            raise synerr(self.peek(-1), "expected '+' or '-'")
        lit = self.expect_type("INTEGER", "expected integer literal")
        return node("IncDecAssign", id=name, rhs_id=rhs_tok.lexeme, op=op, step=int(lit.lexeme))

    # --------------------
    # Expressions
    # --------------------
    BP = {
        "OR": 10,
        "AND": 20,
        "REL": 30,
        "+": 40, "-": 40,
        "*": 50, "/": 50, "%": 50,
        "^": 60,
        "UNARY": 70,
        "CALL": 80,
        "INDEX": 80,
        "ATOM": 90,
    }

    def parse_expr(self, min_bp=0, allow_group=True) -> dict:
        t = self.peek()
        if not t:
            raise synerr(t, "unexpected EOF in expression")

        if (t.type == "ARITH_OP" and t.lexeme == "-") or (t.type == "LOGIC_NOT"):
            self.i += 1
            rhs = self.parse_expr(self.BP["UNARY"], allow_group=allow_group)
            lhs = node("Unary", op=t.lexeme, expr=rhs)
        elif allow_group and t.lexeme == "$":
            self.i += 1
            lhs = self.parse_expr(allow_group=True)
            self.expect_end("expected '$~' to close grouped expression")
        else:
            lhs = self.parse_primary()

        while True:
            t = self.peek()
            if not t:
                break
            if t.lexeme in {"$", "$$~"} and lhs.get("_") == "Id":
                self._require_function(lhs["name"], t)
                lhs = self._finish_call_from_expr(lhs["name"])
                continue
            if t.lexeme == "[":
                self.i += 1
                index_expr = self.parse_expr(allow_group=allow_group)
                self.expect_lex("]", "expected ']'")
                lhs = node("Index", base=lhs, index=index_expr)
                continue
            break

        while True:
            t = self.peek()
            if not t:
                break

            if t.lexeme in {"<", ">", "!", "="}:
                merged = None
                n1 = self.peek(1)
                if t.lexeme in {"<", ">", "!"} and n1 and n1.lexeme == ":":
                    merged = t.lexeme + ":"
                    self.i += 2
                elif t.lexeme == "=" and n1 and n1.lexeme == "=":
                    merged = "=="
                    self.i += 2
                if merged:
                    op = merged
                    lbp, rbp = (self.BP["REL"], self.BP["REL"] + 1)
                    if lbp < min_bp:
                        self.i -= 2
                        break
                    rhs = self.parse_expr(rbp, allow_group=allow_group)
                    lhs = node("Binary", op=op, left=lhs, right=rhs)
                    continue

            if t.type == "LOGIC_OP" and t.lexeme in {"AND", "OR"}:
                op = t.lexeme
                lbp, rbp = (self.BP[op], self.BP[op] + 1)
                if lbp < min_bp:
                    break
                self.i += 1
                rhs = self.parse_expr(rbp, allow_group=allow_group)
                lhs = node("Binary", op=op, left=lhs, right=rhs)
                continue

            if (t.type == "REL_OP") or (t.lexeme in {"<", ">", "==", "<:", ">:", "!:"}):
                op = t.lexeme
                lbp, rbp = (self.BP["REL"], self.BP["REL"] + 1)
                if lbp < min_bp:
                    break
                self.i += 1
                rhs = self.parse_expr(rbp, allow_group=allow_group)
                lhs = node("Binary", op=op, left=lhs, right=rhs)
                continue

            if t.type == "ARITH_OP" and t.lexeme in {"+", "-", "*", "/", "%", "^"}:
                op = t.lexeme
                if op == "^":
                    lbp, rbp = (self.BP["^"], self.BP["^"])
                elif op in {"*", "/", "%"}:
                    lbp, rbp = (self.BP[op], self.BP[op] + 1)
                else:
                    lbp, rbp = (self.BP[op], self.BP[op] + 1)
                if lbp < min_bp:
                    break
                self.i += 1
                rhs = self.parse_expr(rbp, allow_group=allow_group)
                lhs = node("Binary", op=op, left=lhs, right=rhs)
                continue

            break

        return lhs

    def _finish_call_from_expr(self, fname: str) -> dict:
        if self.match_lex("$$~"):
            return node("Call", name=fname, args=[])
        self.expect_lex("$", "expected '$'")
        args = [self.parse_expr()]
        while self.match_lex(","):
            args.append(self.parse_expr())
        self.expect_end("expected '$~'")
        return node("Call", name=fname, args=args)

    def parse_primary(self) -> dict:
        t = self.peek()
        if not t:
            raise synerr(t, "unexpected EOF (primary)")

        if t.type in {"INTEGER", "FLOAT", "STRING_LITERAL", "LOGIC_LIT"}:
            self.i += 1
            return node("Lit", value=t.lexeme, kind=t.type)
        if t.type == "IDENTIFIER":
            tok = t
            self.i += 1
            self._use(tok, context="used")
            return node("Id", name=tok.lexeme)

        raise synerr(t, "expected literal or identifier")

    def _skip_block(self):
        depth = 1
        while not self.at_end() and depth > 0:
            t = self.peek()
            if t.lexeme == "start":
                depth += 1
            elif t.lexeme == "stop":
                depth -= 1
            self.i += 1


# --------------------
# Entry
# --------------------
def main():
    if len(sys.argv) < 2:
        print("Usage: python trilex_parser.py <input_file>")
        return

    path = sys.argv[1]

    scanner.init_scanner(path)

    p = Parser()
    try:
        ast = p.parse_program()
    except ParserError as e:
        p.errors.append(str(e))
        ast = node("Program", imports=[], functions=[], mains=[])

    if p.errors:
        print("Parse: SUCCESS WITH ERRORS")
    else:
        print("Parse: SUCCESS")

    import json
    print(json.dumps(ast, indent=2))

    if p.errors:
        print("\nSyntax/Semantic errors:")
        for e in p.errors:
            print(" -", e)


if __name__ == "__main__":
    main()
