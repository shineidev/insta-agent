# CLAUDE.md – insta-agent

Read `HANDOFF.md` first. It contains the goal, all fixed decisions, verified facts and the milestone plan.

## Project in one sentence
Local Instagram content agent: self-built Python harness + Qwen4 on Basalt (LLM) + Z-Image Turbo via
diffusers (images), phase switching on one 12 GB GPU, critic loop, publishing via Instagram Graph API.

## Working rules
- **Git:** work only on feature branches (`feat/...`, `spike/...`, `docs/...`), one branch + PR per
  milestone/issue on GitHub. **Never commit or push to `main`**, never create releases or tags.
- **Merging:** Claude may merge a PR (squash) only after asking Tobias specifically about *that* PR
  and getting a yes. A general OK does not count; ask again for every PR. (Decided 2026-12-09.)
- **Milestones:** follow the order in `HANDOFF.md` section 5. Finish one milestone (code + tests + docs)
  before starting the next. Reference the issue number in commits and PRs.
- **Decisions:** do not change decisions from `HANDOFF.md` section 2. If one turns out to be impossible,
  stop and ask Tobias with concrete options.
- **No frameworks** for the agent loop (no LangChain, LangGraph, smolagents, CrewAI, …). The harness
  is the learning goal – keep it small and readable.
- **Local only:** no cloud LLM or image APIs. The only external services are the Instagram Graph API
  (+ cloudflared tunnel for media hosting) and a Discord webhook for draft review (added 2026-12-10).

## Code style
- Python 3.12, type hints, small functions, docstrings on public functions.
- Code, comments, commit messages, docs and configs in **English**.
- Readability over cleverness: this code will be explained in a presentation. Prefer explicit loops
  and clear names; add a short comment where a design decision matters ("why", not "what").
- `harness/` must stay generic and must not import anything from `insta_bot/`.
- Guardrails belong in code, not only in prompts (limits, AI disclosure, watermark, approval gate).

## Secrets & data
- Never commit `.env`, `config.toml`, tokens, model files or anything in `output/`.
- Generated images stay local in `output/` (gitignored). Never add images to the repo.
- Read the Instagram token only from environment variables.

## Environment
- Target machine: Windows (PowerShell), RTX 5070 12 GB, 32 GB RAM, conda env `insta-agent`.
- Give shell commands for **PowerShell** unless a script is meant for Git Bash.
- Basalt is started/stopped by `harness/gpu.py`; do not assume it is running.

## Testing
- `pytest` must pass offline (mock LLM, mock image generation, mock Graph API, no GPU needed).
- Every new tool or pipeline phase gets at least one test.
- Real-hardware checks (Basalt, diffusers, Instagram) are done manually on Giad – document the
  exact command and the observed result in the PR description.

## Definition of done (per milestone)
Code + tests green + docs updated (README/`docs/`) + PR with summary, test evidence and open points.
