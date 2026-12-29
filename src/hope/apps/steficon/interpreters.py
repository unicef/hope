import ast
import datetime as dt
from decimal import Decimal
import logging
import re
import sys
import time
import traceback
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.utils.functional import cached_property
from django.utils.module_loading import import_string

from hope.apps.steficon.config import config
from hope.apps.steficon.exception import RuleError

logger = logging.getLogger(__name__)

FORBIDDEN_NAMES = {
    "__import__",
    "breakpoint",
    "compile",
    "delattr",
    "eval",
    "exec",
    "getattr",
    "globals",
    "help",
    "input",
    "locals",
    "open",
    "setattr",
    "type",
    "vars",
}
FORBIDDEN_ATTRS = {
    "__bases__",
    "__builtins__",
    "__class__",
    "__code__",
    "__dict__",
    "__getattribute__",
    "__globals__",
    "__mro__",
    "__subclasses__",
}
FORBIDDEN_FORMAT_ATTRS = {"format", "format_map"}
DUNDER_RE = re.compile(r"(?<!\w)__\w+__")


def _contains_dunder(value: str) -> bool:
    return DUNDER_RE.search(value) is not None


def _literal_errors(node: ast.Constant) -> list[str]:
    value = node.value
    if isinstance(value, bytes):
        try:
            value = value.decode()
        except UnicodeDecodeError:
            return []
    if isinstance(value, str) and _contains_dunder(value):
        return ["Use of dunder attribute names in literals is not allowed."]
    return []


def _node_errors(node: ast.AST) -> list[str]:
    errors: list[str] = []
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        errors.append("Import statements are not allowed in rules.")
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith("_") or node.attr in FORBIDDEN_ATTRS:
            errors.append(f"Access to attribute '{node.attr}' is not allowed.")
        elif node.attr in FORBIDDEN_FORMAT_ATTRS:
            errors.append(f"Use of attribute '{node.attr}' is not allowed.")
    elif isinstance(node, ast.Name) and (node.id in FORBIDDEN_NAMES or node.id.startswith("__")):
        errors.append(f"Use of name '{node.id}' is not allowed.")
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_NAMES:
        errors.append(f"Call to '{node.func.id}' is not allowed.")
    elif isinstance(node, ast.keyword) and node.arg and (node.arg.startswith("_") or node.arg in FORBIDDEN_ATTRS):
        errors.append(f"Use of keyword argument '{node.arg}' is not allowed.")
    elif isinstance(node, ast.Constant):
        errors.extend(_literal_errors(node))
    return errors


def validate_rule_code(code: str) -> None:
    tree = ast.parse(code, mode="exec")

    errors = sorted({error for node in ast.walk(tree) for error in _node_errors(node)})
    if errors:
        raise ValidationError(errors)


def _build_safe_namespace(spec: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        **{
            name: _build_safe_namespace(value) if isinstance(value, dict) else import_string(value)
            for name, value in spec.items()
        }
    )


_ALLOWED_INTERNAL_IMPORTS = {
    "time": SimpleNamespace(time=time.time, localtime=time.localtime, gmtime=time.gmtime),
}


def _safe_import(name: str, *args: Any, **kwargs: Any) -> Any:
    fromlist = kwargs.get("fromlist", args[2] if len(args) > 2 else ())
    level = kwargs.get("level", args[3] if len(args) > 3 else 0)
    if name not in _ALLOWED_INTERNAL_IMPORTS or level or fromlist:
        raise ImportError(f"Import of '{name}' is not allowed in rules.")
    return _ALLOWED_INTERNAL_IMPORTS[name]


class Interpreter:
    def __init__(self, init_string: str) -> None:
        self.init_string = init_string

    def validate(self) -> bool:
        try:
            self.execute()
            return True
        except RuleError as e:
            logger.warning(e)
            raise ValidationError(str(e))

    def get_result(self) -> Any:
        return config.RESULT()


def call_rule(rule_id: UUID, context: dict) -> Any:
    from hope.models import Rule

    rule: Rule = Rule.objects.get(id=rule_id)
    return rule.execute(context)


class PythonExec(Interpreter):
    label = "Python"

    @cached_property
    def code(self) -> Any:
        return compile(self.init_string, "<code>", mode="exec")

    @cached_property
    def safe_modules(self) -> dict[str, SimpleNamespace]:
        return {name: _build_safe_namespace(spec) for name, spec in config.BUILTIN_MODULES.items()}

    def execute(self, context: dict) -> Any:
        gl = {
            "__builtins__": {
                "__name__": __name__,
                "__import__": _safe_import,
                "date": dt.date,
                "bytearray": bytearray,
                "bytes": bytes,
                "Decimal": Decimal,
                "invoke": call_rule,
                "complex": complex,
                "dict": dict,
                "float": float,
                "frozenset": frozenset,
                "int": int,
                "list": list,
                "memoryview": memoryview,
                "range": range,
                "set": set,
                "str": str,
                "tuple": tuple,
                **self.safe_modules,
            }
        }

        pts = self.get_result()
        locals_ = {}
        locals_["context"] = context
        locals_["result"] = pts
        try:
            validate_rule_code(self.init_string)
            exec(compile(self.init_string, "<code>", mode="exec"), gl, locals_)  # noqa
        except SyntaxError as err:
            error_class = err.__class__.__name__
            detail = err.args[0]
            line_number = err.lineno
            raise RuleError(
                rule=self,
                error_class=error_class,
                detail=detail,
                line_number=line_number,
                traceback=None,
            )
        except (TypeError, ValueError, NameError, AttributeError, IndexError, KeyError, ZeroDivisionError) as err:
            logger.warning(err)
            error_class = err.__class__.__name__
            detail = err.args[0]
            cl, exc, tb = sys.exc_info()
            line_number = traceback.extract_tb(tb)[-1][1]
            raise RuleError(
                rule=self,
                error_class=error_class,
                detail=detail,
                line_number=line_number,
                traceback=traceback,
            )
        else:
            return pts

    def validate(self) -> bool:
        try:
            validate_rule_code(self.init_string)
        except SyntaxError as e:
            raise ValidationError(str(e)) from e
        return True


interpreters: list[type[Interpreter]] = [
    PythonExec,
]
mapping: dict[str, type[Interpreter]] = {a.label.lower(): a for a in interpreters}
