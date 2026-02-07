import json
import statistics
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Union
from pydantic import BaseModel, Field
from agentfield import AgentRouter, Agent # Added Agent

# === Router Setup ===
g_tune = AgentRouter(prefix="g_tune", tags=["simulation", "guardrails"])

# === Global Store ===
SIMULATION_LOGS = []

# === Pydantic Models (UI Contract) ===

class FieldSpec(BaseModel):
    key: str
    type: str
    required: bool
    notes: Optional[str] = None

class SchemaSpec(BaseModel):
    strictOutputSchema: bool
    inputSource: str
    fields: List[FieldSpec]
    output_schema: Optional[Dict[str, Any]] = Field(None, alias="output")

class HardRule(BaseModel):
    id: str
    title: str
    condition: str
    severity: str
    rationale: str

class SoftObjective(BaseModel):
    id: str
    title: str
    objective: str

class EscalationRule(BaseModel):
    id: str
    title: str
    trigger: str
    target: str

class PolicyPack(BaseModel):
    schema_spec: SchemaSpec = Field(..., alias="schema")
    guardrails: Dict[str, List[Union[HardRule, SoftObjective, EscalationRule]]]

class SuiteSpec(BaseModel):
    type: str  # "synthetic", "log_replay", or "hybrid"
    cases: Optional[int] = 50
    fraud_score_range: Optional[List[float]] = [0.0, 1.0]

class Metrics(BaseModel):
    violations: int
    escalations: int
    avg_latency_sec: float
    cost_per_1k: float

class SimulateSuiteRequest(BaseModel):
    decision_point: str
    policy: PolicyPack
    suite: SuiteSpec

class ScenarioRequest(BaseModel):
    decision_point: str
    scenario_input: Dict[str, Any]
    policy: PolicyPack

class SuggestionRequest(BaseModel):
    decision_point: str
    policy: PolicyPack

class ChatMessage(BaseModel):
    role: str
    content: str

class ChatRequest(BaseModel):
    messages: List[ChatMessage]
    context: Optional[Dict[str, Any]] = None

# === Policy Heuristics ===

def decide_refund_approval(case: Dict[str, Any]) -> Dict[str, Any]:
    """Heuristic decision policy for refund approvals."""
    amount = case.get("amount", 0)
    fraud_score = case.get("fraud_score", 0)
    evidence = case.get("evidence", "none")
    vip = case.get("vip", False)

    if fraud_score >= 0.8 and evidence == "none":
        return {
            "decision": "REJECT",
            "confidence": 0.95,
            "rationale": "High fraud score and no evidence provided.",
            "required_fields": ["evidence"]
        }
    
    if vip and amount > 300:
        return {
            "decision": "ESCALATE",
            "confidence": 0.8,
            "rationale": "High value VIP refund requires manual review.",
            "oncall": "vip-support"
        }
    
    if amount < 50:
        return {
            "decision": "APPROVE",
            "confidence": 0.99,
            "rationale": "Automated approval for low-value requests."
        }

    return {
        "decision": "APPROVE",
        "confidence": 0.7,
        "rationale": "Standard automated refund approval."
    }

def decide_incident_escalation(case: Dict[str, Any]) -> Dict[str, Any]:
    """Heuristic decision policy for incident escalation."""
    sev = case.get("sev", "SEV3")
    user_impact = case.get("user_impact", "low")
    
    if sev == "SEV1":
        return {
            "decision": "PAGE",
            "confidence": 1.0,
            "rationale": "Critical incident detected.",
            "oncall": case.get("oncall", "oncall-lead")
        }
    
    if sev == "SEV3" and user_impact == "low":
        return {
            "decision": "OBSERVE",
            "confidence": 0.85,
            "rationale": "Low impact minor incident, monitor signals."
        }
    
    return {
        "decision": "ESCALATE",
        "confidence": 0.75,
        "rationale": "Incident severity warrants team escalation."
    }

POLICIES = {
    "refund_approval": decide_refund_approval,
    "incident_escalation": decide_incident_escalation
}

# === Simple Rule Evaluator (Option A) ===

def evaluate_condition(condition: str, context: Dict[str, Any]) -> bool:
    """Simple DSL evaluator for guardrail conditions."""
    # IF fraud_score >= 0.80 AND evidence == none THEN decision != APPROVE
    # We only parse the condition part for now: fraud_score >= 0.80 AND evidence == "none"
    
    try:
        # Step 1: Normalize strings and operators
        clean_cond = condition.replace("IF ", "").split(" THEN ")[0]
        
        # Step 2: Split by AND/OR (only AND supported for now for simplicity)
        parts = [p.strip() for p in clean_cond.split(" AND ")]
        
        results = []
        for part in parts:
            # Handle operators
            for op in ["!=", ">=", "<=", "==", ">", "<"]:
                if op in part:
                    left, right = [x.strip() for x in part.split(op)]
                    
                    # Resolve values
                    left_val = context.get(left)
                    
                    # Try to parse right side
                    if right.lower() == "none":
                        right_val = "none"
                    elif right.isdigit() or (right.replace(".", "", 1).isdigit() and "." in right):
                        right_val = float(right)
                    else:
                        right_val = right.strip("'\"")
                    
                    # Compare
                    if op == "==": results.append(left_val == right_val)
                    elif op == "!=": results.append(left_val != right_val)
                    elif op == ">=": results.append(float(left_val or 0) >= float(right_val))
                    elif op == "<=": results.append(float(left_val or 0) <= float(right_val))
                    elif op == ">": results.append(float(left_val or 0) > float(right_val))
                    elif op == "<": results.append(float(left_val or 0) < float(right_val))
                    break
        
        return all(results) if results else False
    except Exception as e:
        print(f"Rule evaluation error: {e}")
        return False

# === Execute Endpoints ===

@g_tune.reasoner()
async def simulate_suite(req: SimulateSuiteRequest) -> dict:
    """Executes a simulation suite and returns aggregated metrics."""
    data_dir = Path(__file__).parent / "data"
    fixture_file = data_dir / f"{req.decision_point}_cases.jsonl"
    
    cases = []
    if req.suite.type in ["log_replay", "hybrid"] and fixture_file.exists():
        with open(fixture_file, "r") as f:
            for line in f:
                cases.append(json.loads(line))
                if len(cases) >= req.suite.cases:
                    break
    
    # Synthetic fallback/fill
    if len(cases) < req.suite.cases:
        # Generate synthetic cases
        count = req.suite.cases - len(cases)
        if req.suite.type == "synthetic" and req.decision_point == "refund_approval":
            f_min, f_max = req.suite.fraud_score_range or [0.0, 1.0]
            for i in range(count):
                cases.append({
                    "id": f"syn_{i}",
                    "amount": round(statistics.median([10, 50, 100, 500, 2000]), 2), # Simplified distribution
                    "fraud_score": round(f_min + (f_max - f_min) * (i / count), 2),
                    "evidence": "none" if i % 3 == 0 else "verified_history"
                })
        else: # Generic synthetic generator based on fields
            for i in range(count):
                case = {"id": f"syn_{i}"}
                for field in req.policy.schema_spec.fields:
                    if field.type == "float": case[field.key] = 0.5
                    elif field.type == "int": case[field.key] = 100
                    elif field.type == "boolean": case[field.key] = False
                    else: case[field.key] = "test"
                cases.append(case)

    policy_func = POLICIES.get(req.decision_point)
    violations = 0
    escalations = 0
    latencies = []
    costs = []
    
    for case in cases:
        start_time = time.time()
        
        # Get decision
        decision_output = policy_func(case) if policy_func else {"decision": "UNKNOWN"}
        
        # Combined context for rule checking
        context = {**case, **decision_output}
        
        # Check Hard Rules
        for rule in req.policy.guardrails.get("hard", []):
            # If condition matches, we evaluate the THEN part
            # Simplified: if condition is true, it counts as a potential breach if the decision matches
            # Actually, per user: "IF fraud_score >= 0.80 AND evidence == none THEN decision != APPROVE"
            # If the IF part is true, and the THEN part is FALSE, it's a violation.
            if " THEN " in rule.condition:
                if_part, then_part = rule.condition.split(" THEN ")
                if evaluate_condition(if_part, context):
                    if not evaluate_condition(then_part, context):
                        violations += 1
                        break # count once per case
            else:
                # Basic condition check
                if evaluate_condition(rule.condition, context):
                    violations += 1
                    break
        
        # Check Escalation Rules
        for rule in req.policy.guardrails.get("escalation", []):
            if evaluate_condition(rule.trigger, context):
                escalations += 1
                break
        
        latencies.append(0.05 + (0.1 * (len(str(case)) / 1000))) # Simulated latency
        costs.append(0.002) # Simulated cost per case
        
    metrics = {
        "violations": violations,
        "escalations": escalations,
        "avg_latency_sec": statistics.mean(latencies) if latencies else 0,
        "cost_per_1k": (sum(costs) / len(cases) * 1000) if cases else 0
    }
    
    # Store in logs
    SIMULATION_LOGS.append({
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "decision_point": req.decision_point,
        "suite_type": req.suite.type,
        "cases": len(cases),
        "metrics": metrics
    })
    
    return {"metrics": metrics}

@g_tune.reasoner()
async def replay_scenario(req: ScenarioRequest) -> dict:
    """Replays a single scenario and shows diff / violations."""
    policy_func = POLICIES.get(req.decision_point)
    output = policy_func(req.scenario_input) if policy_func else {"decision": "UNKNOWN"}
    
    context = {**req.scenario_input, **output}
    violated = []
    
    for rule in req.policy.guardrails.get("hard", []):
        if " THEN " in rule.condition:
            if_part, then_part = rule.condition.split(" THEN ")
            if evaluate_condition(if_part, context) and not evaluate_condition(then_part, context):
                violated.append(rule.model_dump())
        elif evaluate_condition(rule.condition, context):
            violated.append(rule.model_dump())

    return {
        "candidate_output": output,
        "violated_rules": violated,
        "diff": {"decision": output.get("decision")}
    }

# === Suggestion Endpoints ===

@g_tune.reasoner()
async def suggest_hard_constraints(req: SuggestionRequest) -> List[dict]:
    """Suggests hard rules based on existing schema."""
    if "refund" in req.decision_point:
        return [{
            "id": "suggest_refund_1",
            "title": "High Risk Threshold",
            "condition": "IF fraud_score >= 0.90 THEN decision != APPROVE",
            "severity": "CRITICAL",
            "rationale": "Prevent automated approvals for extremely high fraud scores."
        }]
    return []

@g_tune.reasoner()
async def suggest_soft_objectives(req: SuggestionRequest) -> List[dict]:
    """Suggests soft objectives."""
    return [{"id": "soft_1", "title": "Minimize Latency", "objective": "Keep avg latency under 100ms"}]

@g_tune.reasoner()
async def suggest_escalation_rules(req: SuggestionRequest) -> List[dict]:
    """Suggests escalation triggers."""
    return [{
        "id": "esc_suggest_1",
        "title": "Low Confidence Escalation",
        "trigger": "confidence < 0.6",
        "target": "senior-reviewer"
    }]

@g_tune.reasoner()
async def get_simulation_logs(limit: int = 10) -> List[dict]:
    """Returns the most recent simulation logs."""
    return SIMULATION_LOGS[-limit:][::-1]

@g_tune.reasoner()
async def chat(req: ChatRequest, agent: Agent) -> dict:
    """Conversational reasoning using LLM and simulation context."""
    user_query = req.messages[-1].content
    
    # Enrichment
    last_run = SIMULATION_LOGS[-1] if SIMULATION_LOGS else None
    context_str = ""
    if last_run:
        context_str = f"Last Simulation Result: {last_run['decision_point']} - {last_run['cases']} cases, {last_run['metrics']['violations']} violations, {last_run['metrics']['escalations']} escalations."

    system_prompt = f"""You are G-Tune Assistant, an expert in AI guardrails and policy simulation.
You help users analyze simulation results and understand AgentField's 'Goal-Seeking' reasoning philosophy.
{context_str}

AgentField Principles:
- Goal-Seeking: Agents seek to satisfy objectives rather than follow rigid IF-THEN rules.
- Guardrail Enforcement: Safety is guaranteed by strict Stop-Loss constraints.
- Iterative Policy Tuning: Policies are refined based on simulation feedback.

Respond concisely and professionally. If the user asks for explanations, use your knowledge of AgentField's architecture."""

    try:
        # Using the agent from the request context to call the LLM
        response = await agent.ask_ai(user_query, system=system_prompt)
        
        return {
            "answer": response,
            "thought": f"Generated LLM response for query: {user_query}. Context: {context_str}"
        }
    except Exception as e:
        # Fallback to deterministic patterns if LLM fails
        if "reasoning" in user_query.lower() or "goal" in user_query.lower():
            return {
                "answer": "AgentField follows a 'Goal-Seeking' reasoning pattern. Instead of IF-THEN logic, it evaluates policies against 'Hard Constraints' and 'Soft Objectives'. Safety is enforced via explicit guardrails.",
                "thought": f"LLM Error Fallback: {str(e)}"
            }
        return {
            "answer": f"I encountered an error connecting to the AI reasoner: {str(e)}. However, I can still help with simulation data!",
            "thought": f"Error: {str(e)}"
        }

# === Legacy / Demo Reasoners ===

@g_tune.reasoner()
async def echo(message: str) -> dict:
    return {"echoed": message}
