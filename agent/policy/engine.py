from agent.runtime.models import Action


class PolicyViolation(Exception):
    pass


def validate_action(action: Action, state, registry, principal):
    tool_action = action.type in {"CALL_TOOL", "CALL_TOOLS_PARALLEL"}
    if (action.type == "CALL_TOOL" and len(action.calls) != 1) or (tool_action and not action.calls) or (not tool_action and action.calls):
        raise PolicyViolation("invalid action shape")
    if state.tool_calls + len(action.calls) > state.limits.max_tool_calls:
        raise PolicyViolation("tool budget exceeded")
    for call in action.calls:
        try:
            tool = registry.get(call.name)
        except KeyError:
            raise PolicyViolation("unregistered tool") from None
        if not tool.required_permissions <= principal.permissions:
            raise PolicyViolation("permission denied")
        # Initial agent runtime is read-only. Mutations need a separate approval workflow.
        if tool.side_effect_level != "read":
            raise PolicyViolation("agent mutation disabled")
        if call.name == "profile" and call.parameters.get("user_id") != principal.user_id:
            raise PolicyViolation("profile ownership mismatch")
