"""The multi-agent team tool: one goal in, researcher/planner/builder/reviewer
pipeline out (jarvis/brain/team.py, design in docs/MULTI_AGENT.md). Off unless
TEAM is on. The team never publishes, uploads, deletes, or overwrites approved
files; a finished video lands classified REVIEW_BEFORE_POSTING for the owner.
"""
from .tools import tool, ToolError


@tool("team_task", 'args {"goal": "...", "kind": "video, research, build or general"} - run the multi-agent team on a goal until it is done or a human decision is needed')
def team_task(args):
    goal = str((args or {}).get("goal") or "").strip()
    if not goal:
        raise ToolError("what should the team do?")
    kind = str((args or {}).get("kind") or "general").lower().strip() or "general"
    from ..brain import team
    if not team.enabled():
        return "The agent team is off. Set TEAM=on in the .env file, then ask me again."
    try:
        result = team.run_task(goal, kind)
    except ValueError as exc:
        raise ToolError(str(exc))
    if result.get("status") == "done":
        return (f"Team done: {goal[:80]}. The reviewer approved it. "
                f"Files are in the team outbox, classified for your review before anything is posted.")
    if result.get("status") == "needs_user":
        question = result.get("question") or result.get("reason") or "it needs your decision"
        return f"The team stopped and needs you: {question}. The full packet is saved in data/team/{result.get('task_id')}."
    return "The team could not finish that. The packet and error log are saved in data/team."


@tool("ask_agent", 'args {"agent": "codex, grok, claude, opencode, hermes or ollama", "goal": "..."} - ask one installed AI engine directly, like a shortcut for that terminal program')
def ask_agent(args):
    agent = str((args or {}).get("agent") or "").lower().strip()
    goal = str((args or {}).get("goal") or "").strip()
    if not goal:
        raise ToolError("what should I ask that agent?")
    from ..brain import dispatch
    result = dispatch.agent_shortcut(agent, goal)
    if not result.get("ok"):
        raise ToolError(result.get("reason") or "that agent gave no answer")
    text = " ".join(str(result.get("text") or "").split())[:600]
    return f"{agent}: {text} Full answer saved at {result.get('file')}."


@tool("dispatch_task", 'args {"goal": "..."} - sort any goal to the right specialist automatically: video, code, research, image, ascii, 3d, or a desktop queue for Hermes')
def dispatch_task(args):
    goal = str((args or {}).get("goal") or "").strip()
    if not goal:
        raise ToolError("what should I hand to the team?")
    from ..brain import dispatch, team
    if not team.enabled():
        return "The agent team is off. Set TEAM=on in the .env file, then ask me again."
    result = dispatch.run_auto(goal)
    if result.get("status") == "queued":
        return f"Queued ({result.get('kind')}): {goal[:80]}. Saved at {result['files'][0]} for the next matching session."
    if result.get("status") == "done":
        where = result.get("outbox") or (result.get("files") or ["the team outbox"])[0]
        return f"Done ({result.get('kind')}): {goal[:80]}. Saved at {where}."
    if result.get("status") == "needs_user":
        return f"That needs you for one decision: {result.get('question') or result.get('reason')}. Packet in data/team/{result.get('task_id')}."
    raise ToolError(result.get("reason") or "I could not do that one")


@tool("team_health", 'args {} - which AI engines are installed and ready on this laptop, Ollama models, free RAM, team cloud calls today')
def team_health(args):
    from ..brain import dispatch
    info = dispatch.health()
    ready = [name for name, row in sorted(info["engines"].items()) if row.get("installed")]
    return (f"Engines ready: {', '.join(ready)}. Ollama models: {len(info['ollama_models'])}. "
            f"Free RAM {info['free_mb']} MB. Team cloud calls today: {info['cloud_today']}.")


@tool("higgsfield_job", 'args {"prompt": "...", "model": "seedance_2_5, kling3_0, minimax_h3, marketing_studio_video or clipify", "aspect": "9:16 or 16:9"} - queue a Higgsfield AI video job (run by Hermes with the Higgsfield connector; cost is preflighted and confirmed there, never spent silently)')
def higgsfield_job(args):
    prompt = str((args or {}).get("prompt") or "").strip()
    if not prompt:
        raise ToolError("what should the Higgsfield video show?")
    from ..brain import dispatch, team
    if not team.enabled():
        return "The agent team is off. Set TEAM=on in the .env file, then ask me again."
    path = dispatch.queue_higgsfield(prompt, str((args or {}).get("model") or ""), str((args or {}).get("aspect") or ""))
    return f"Higgsfield job queued at {path}. A Hermes session will preflight the credit cost with you before generating anything."
