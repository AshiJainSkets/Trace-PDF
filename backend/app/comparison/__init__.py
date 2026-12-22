# AJ11: Importing these modules runs their @register decorators, which fills the rule list in base.RULES.
from . import tag_rules, removal_rules, instruction_rules, colour_rules  # noqa: F401
from .base import PairContext, Verdict, evaluate_request  # noqa: F401
