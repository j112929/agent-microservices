from agent.runtime.models import Action


class PolicyViolation(Exception):
    pass


def validate_action(action: Action, state, registry, principal):
    if action.type == "DELEGATE":
        if state.active_agent != "supervisor" or action.agent_role not in {"search", "analysis", "operation"}:
            raise PolicyViolation("only supervisor may delegate to a registered specialist")
    elif action.agent_role is not None:
        raise PolicyViolation("agent_role is only valid for delegation")
    if action.type == "RETURN" and state.active_agent in {"single", "supervisor"}:
        raise PolicyViolation("only specialists may return")
    tool_action = action.type in {"CALL_TOOL", "CALL_TOOLS_PARALLEL"}
    if (action.type == "CALL_TOOL" and len(action.calls) != 1) or (tool_action and not action.calls) or (not tool_action and action.calls):
        raise PolicyViolation("invalid action shape")
    if state.tool_calls + len(action.calls) > state.limits.max_tool_calls:
        raise PolicyViolation("tool budget exceeded")
    from agent.coordination.roles import ROLE_TOOLS
    for call in action.calls:
        if state.active_agent != 'single' and call.name not in ROLE_TOOLS.get(state.active_agent, frozenset()):
            raise PolicyViolation('tool outside specialist scope')
        try:
            tool = registry.get(call.name)
        except KeyError:
            raise PolicyViolation("unregistered tool") from None
        if not tool.required_permissions <= principal.permissions:
            raise PolicyViolation("permission denied")
        # Initial agent runtime is read-only. Mutations need a separate approval workflow.
        if tool.side_effect_level != "read" and (state.active_agent != "operation" or not tool.idempotency_support):
            raise PolicyViolation("mutations require operation agent and downstream idempotency")
        if call.name in {"profile", "job", "storage"} and call.parameters.get("user_id") != principal.user_id:
            raise PolicyViolation("profile ownership mismatch")
