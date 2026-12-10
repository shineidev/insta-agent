# insta-agent

Local Instagram content agent with a **self-built Python harness**. A local LLM (Qwen4-35B-A3B on
[Basalt](https://github.com/jesdga95/basalt)) plans absurd, hyperrealistic image posts, a local image
model (Z-Image Turbo via `diffusers`) renders them, and the result is published to Instagram with clear
AI labeling. Everything except the Instagram Graph API runs on one Windows PC with a 12 GB GPU.

See [`HANDOFF.md`](HANDOFF.md) for goals, decisions and milestones, and [`CLAUDE.md`](CLAUDE.md) for
working rules.

## Status

| Milestone | State |
|---|---|
| M0 Basalt on 12 GB | done – see [`docs/SETUP_BASALT.md`](docs/SETUP_BASALT.md) |
| M1 Skeleton + harness core | done (#9) |
| M2 GPU phase switching | done – unload/load, ~33 s per switch |
| M3 Image generation | done – Z-Image Turbo 4-bit, 16 s/image, see [`docs/SETUP_IMAGEGEN.md`](docs/SETUP_IMAGEGEN.md) |
| M4 Agents + pipeline | done – dry run on Giad: 5 min per post incl. one critic retry |
| M5–M7 | open |

## Setup (Windows, PowerShell)

```powershell
conda env create -f environment.yml
conda activate insta-agent
Copy-Item config.example.toml config.toml   # adjust base_url / model if needed
Copy-Item .env.example .env                 # Instagram token, needed from M5 on
```

## Usage

```powershell
pytest                    # offline tests, no GPU or server needed
python main.py check      # smoke test against a running Basalt server (models, chat, tool call)
python main.py gpu-check  # measure GPU phase switching (unload/load or restart)
python main.py image-check  # release GPU, render + watermark one test image, reload the LLM
python main.py run --dry-run  # full pipeline, nothing is posted
python main.py ig-check   # Instagram token + publishing quota (see docs/SETUP_INSTAGRAM.md)
python main.py stats      # summary of all runs (output/runs.csv)
python main.py run        # create and publish one post to [publish].targets (Discord and/or Instagram)
python main.py run --brief "a pun with a double meaning"   # optional direction for the planner
.\scripts\scheduler.ps1 install   # daily run at 18:00, on/off: scripts\scheduler-on.cmd / scheduler-off.cmd (docs/SCHEDULER.md)
```

**All commands with paths, where the results are, troubleshooting: [`docs/COMMANDS.md`](docs/COMMANDS.md).**


## Harness at a glance

| File | Building block |
|---|---|
| `harness/llm.py` | Model: OpenAI-compatible client, retries, `<think>` stripping, usage stats (tokens/s) |
| `harness/tools.py` | Tools: Python function + docstring → JSON schema, validated and safe execution |
| `harness/agent.py` | Loop + guardrails: native tool calls or JSON fallback, `max_steps`, approval gate, `stop_tools` |
| `harness/gpu.py` | GPU phase switching: start/stop Basalt, `/unload` + `/load`, health checks, timeouts |
| `harness/trace.py` | Observability: JSONL trace of every model call and tool call |
| `harness/config.py` | Config: `config.toml` over defaults, secrets only from environment / `.env` |

`harness/` is generic and never imports from `insta_bot/`.

Minimal example:

```python
from harness.agent import Agent, AgentConfig
from harness.config import load_config
from harness.llm import LLMClient
from harness.tools import ToolRegistry
from harness.trace import Tracer

registry = ToolRegistry()

@registry.register()
def save_idea(topic: str) -> str:
    """Save a post idea.

    Args:
        topic: the absurd scene in a few words
    """
    return f"saved {topic}"

llm = LLMClient.from_config(load_config()["llm"])
agent = Agent(llm, registry, AgentConfig("You plan Instagram posts.", stop_tools=("save_idea",)),
              tracer=Tracer("output/traces/demo.jsonl"))
result = agent.run("Plan one post.")
print(result.final, result.stats, llm.stats.as_dict())
```
