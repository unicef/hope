import ast
import datetime as dt
from decimal import Decimal
import importlib
import logging
import sys
import traceback
from typing import Any
from uuid import UUID

from django.core.exceptions import ValidationError
from django.utils.functional import cached_property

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


def validate_rule_code(code: str) -> None:
    tree = ast.parse(code, mode="exec")

    errors: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            errors.append("Import statements are not allowed in rules.")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in FORBIDDEN_ATTRS:
                errors.append(f"Access to attribute '{node.attr}' is not allowed.")
        elif isinstance(node, ast.Name):
            if node.id in FORBIDDEN_NAMES or node.id.startswith("__"):
                errors.append(f"Use of name '{node.id}' is not allowed.")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_NAMES:
                errors.append(f"Call to '{func.id}' is not allowed.")
    if errors:
        # keep message stable-ish but explicit
        raise ValidationError(sorted(set(errors)))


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

    def execute(self, context: dict) -> Any:
        gl = {
            "__builtins__": {
                "__name__": __name__,
                # AST validation blocks imports in rule code; stdlib helpers such as
                # datetime.date.today() still resolve internal imports via builtins.
                "__import__": __import__,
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
            }
        }
        for module_name in config.BUILTIN_MODULES:
            try:
                mod = importlib.import_module(module_name)
                gl["__builtins__"][module_name] = mod
            except ImportError as e:
                logger.exception(e)

        pts = self.get_result()
        locals_ = {}
        locals_["context"] = context
        locals_["result"] = pts
        try:
            # Defence-in-depth: validate before execution even when callers skip validate().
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
