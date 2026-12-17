from collections.abc import Callable
from datetime import datetime
from time import perf_counter
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from sqlalchemy.engine import Engine

from app.decisions.routing import Route
from app.decisions.scoring import Assessment, assess
from app.decisions.store import DecisionInput, DecisionStore, DecisionWork
from app.qualification.service import Qualifier
from app.qualification.worker import QualificationWorker
from app.runtime import utc_now
from app.settings import Settings
from app.telemetry import emit


class GraphState(TypedDict, total=False):
    work: DecisionWork | None
    inputs: DecisionInput
    assessment: Assessment
    route: Route
    result: dict


class ConversationWorkflow:
    def __init__(
        self,
        engine: Engine,
        settings: Settings,
        qualifier: Qualifier,
        *,
        clock: Callable[[], datetime] = utc_now,
        variant: str = "B",
        evaluation: bool = False,
    ):
        self.clock = clock
        self.store = DecisionStore(engine, settings)
        self.qualification = QualificationWorker(
            engine, qualifier, clock=clock, variant=variant, evaluation=evaluation
        )
        builder = StateGraph(GraphState)
        builder.add_node("load", self._load)
        builder.add_node("qualify", self._qualify)
        builder.add_node("update_facts", self._update_facts)
        builder.add_node("score", self._score)
        builder.add_node("route", self._route)
        builder.add_node("persist", self._persist)
        builder.add_edge(START, "load")
        builder.add_conditional_edges(
            "load",
            lambda state: "update_facts" if state["work"] else "qualify",
            ["update_facts", "qualify"],
        )
        builder.add_conditional_edges(
            "qualify",
            lambda state: "update_facts" if state["work"] else END,
            ["update_facts", END],
        )
        builder.add_edge("update_facts", "score")
        builder.add_edge("score", "route")
        builder.add_edge("route", "persist")
        builder.add_edge("persist", END)
        self.graph = builder.compile()

    def run_next(self) -> dict:
        # Graph state includes private evidence. Offline runs never export it.
        start = perf_counter()
        with tracing_context(enabled=False):
            state = self.graph.invoke({"work": None})
        result = state["result"]
        work = state.get("work")
        if work is not None and result.get("label"):
            fields = {
                "mode": self.qualification.qualifier.mode,
                "label": result["label"],
                "score": result["score"],
                "confidence": result["confidence"],
                "policy_version": result.get("policy_version", "v1"),
                "prompt_version": work.prompt_version,
                "duration_ms": (perf_counter() - start) * 1000,
                "status": "success",
            }
            emit("scoring", work.event_id or work.id, **fields)
            emit("routing", work.event_id or work.id, action=result["action"], **fields)
        return result

    def _load(self, _state: GraphState) -> GraphState:
        return {"work": self.store.next_work(self.clock())}

    def _qualify(self, _state: GraphState) -> GraphState:
        qualification = self.qualification.run_next(for_routing=True)
        return {
            "work": self.store.next_work(self.clock()),
            "result": qualification
            if qualification is not None
            else {"status": "IDLE"},
        }

    def _update_facts(self, state: GraphState) -> GraphState:
        return {"inputs": self.store.load_facts(state["work"])}

    @staticmethod
    def _score(state: GraphState) -> GraphState:
        inputs = state["inputs"]
        return {
            "assessment": assess(
                inputs.facts,
                provisional=inputs.provisional,
                unsupported_claim=inputs.unsupported_claim,
            )
        }

    def _route(self, state: GraphState) -> GraphState:
        return {
            "route": self.store.read_routing(
                state["work"], state["inputs"], state["assessment"]
            )
        }

    def _persist(self, state: GraphState) -> GraphState:
        return {
            "result": self.store.persist(
                state["work"],
                state["inputs"],
                state["assessment"],
                state["route"],
                self.clock(),
            )
        }
