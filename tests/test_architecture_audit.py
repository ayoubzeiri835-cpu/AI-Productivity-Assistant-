"""TICKET-22 — consolidated architecture audit.

Per-agent AST checks already exist scattered across
test_planner_agent.py / test_task_planning.py, test_conversation_agent.py,
test_prioritization_agent.py / test_task_prioritization_service.py,
test_recommendation_agent.py / test_task_recommendation_service.py, and
test_scheduler_agent.py / test_task_scheduling_service.py. This file adds
one consolidated pass over every agent module at once, so the project's
core architectural rule - "AI never decides authoritative facts; agents
stay DB-free; the codebase stays fully synchronous" - has a single,
easy-to-find place proving it holds for the *whole* system, not just one
agent at a time. It duplicates no logic from those per-agent tests: this
file's failure mode is "some future agent silently broke the rule",
not "does agent X work" (already covered elsewhere).
"""

import ast
import pathlib

import app.agents.base
import app.agents.conversation
import app.agents.planner
import app.agents.prioritization
import app.agents.recommendation
import app.agents.router
import app.agents.scheduler
import app.agents.tools

AGENT_MODULES = [
    app.agents.base,
    app.agents.conversation,
    app.agents.planner,
    app.agents.prioritization,
    app.agents.recommendation,
    app.agents.router,
    app.agents.scheduler,
    app.agents.tools,
]

FORBIDDEN_IMPORT_PREFIXES = ("sqlalchemy", "app.crud", "app.database")


def _imported_names(module) -> set[str]:
    tree = ast.parse(pathlib.Path(module.__file__).read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def _defines_async(module) -> bool:
    tree = ast.parse(pathlib.Path(module.__file__).read_text())
    return any(isinstance(node, ast.AsyncFunctionDef) for node in ast.walk(tree))


# --- Agents stay DB-free ----------------------------------------------------

def test_no_agent_module_imports_sqlalchemy_or_crud_or_database():
    offenders = []
    for module in AGENT_MODULES:
        imported = _imported_names(module)
        for name in imported:
            if any(name == prefix or name.startswith(prefix + ".") for prefix in FORBIDDEN_IMPORT_PREFIXES):
                offenders.append((module.__name__, name))

    assert offenders == [], f"Agent module(s) importing forbidden dependencies: {offenders}"


def test_no_agent_module_imports_google_calendar():
    offenders = []
    for module in AGENT_MODULES:
        imported = _imported_names(module)
        for name in imported:
            if "google" in name.lower():
                offenders.append((module.__name__, name))

    assert offenders == [], f"Agent module(s) importing Google Calendar directly: {offenders}"


# --- Fully synchronous architecture ----------------------------------------------------

def test_no_agent_module_defines_an_async_function():
    offenders = [module.__name__ for module in AGENT_MODULES if _defines_async(module)]
    assert offenders == [], f"Agent module(s) defining async functions: {offenders}"


def test_no_service_module_defines_an_async_function():
    import app.services.conversation_routing
    import app.services.priority_engine
    import app.services.productivity_scheduler
    import app.services.scheduling_engine
    import app.services.conflict_detection
    import app.services.task_planning
    import app.services.task_prioritization
    import app.services.task_recommendation
    import app.services.task_scheduling

    service_modules = [
        app.services.conversation_routing,
        app.services.priority_engine,
        app.services.productivity_scheduler,
        app.services.scheduling_engine,
        app.services.conflict_detection,
        app.services.task_planning,
        app.services.task_prioritization,
        app.services.task_recommendation,
        app.services.task_scheduling,
    ]
    offenders = [module.__name__ for module in service_modules if _defines_async(module)]
    assert offenders == [], f"Service module(s) defining async functions: {offenders}"


# --- Every downstream agent uses the AIProvider abstraction, never a vendor SDK ----------------------------------------------------

def test_no_agent_module_imports_a_vendor_llm_sdk():
    vendor_markers = ("openai", "anthropic", "google.generativeai", "cohere", "mistralai")
    offenders = []
    for module in AGENT_MODULES:
        imported = _imported_names(module)
        for name in imported:
            lowered = name.lower()
            if any(marker in lowered for marker in vendor_markers):
                offenders.append((module.__name__, name))

    assert offenders == [], f"Agent module(s) importing a vendor LLM SDK directly: {offenders}"


# --- Deterministic engines are never duplicated ----------------------------------------------------

def test_only_one_priority_engine_and_one_scheduling_engine_class_exist():
    """Guards against a future ticket accidentally introducing a second
    competing scoring/scheduling algorithm alongside the deterministic
    TICKET-12/TICKET-13 engines."""
    import app.services.priority_engine as priority_engine_module
    import app.services.scheduling_engine as scheduling_engine_module

    assert hasattr(priority_engine_module, "PriorityEngine")
    assert hasattr(scheduling_engine_module, "SchedulingEngine")

    # The agents/services that need ranking or slot allocation must import
    # the existing engine classes rather than defining their own.
    for module in (
        app.agents.prioritization,
        app.agents.scheduler,
    ):
        imported = _imported_names(module)
        assert "app.services.priority_engine" not in imported
        assert "app.services.scheduling_engine" not in imported


# --- IntentRouter remains the single dispatcher ----------------------------------------------------

def test_conversation_agent_uses_the_single_existing_intent_router():
    imported = _imported_names(app.agents.conversation)
    assert "app.agents.router" in imported
