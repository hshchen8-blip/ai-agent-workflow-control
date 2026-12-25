# AI agent workflow control

[日本語](README.md)

A system that controls work done by several AI agents and tools through stage order, checks, human approval and automatic invalidation. It is not a video generation model. This is an extract from a personal project that I designed and built alone, chosen to show the main design decisions.

[![Cover of an episode made with the system](showcase/assets/cover.jpg)](https://www.youtube.com/watch?v=RFxrKgq0-Yk)

As a real test, I used it to make a gaming show and music videos in Japanese, English and Chinese in about two working days. AI did the work from planning to release preparation, and a person only reviewed and approved. The image links to the finished episode (YouTube, Japanese).

## Why I built it

To grow my AI engineering skills in practice. Small prototypes don't teach you how stages connect, how to handle rework, or how to fix something after release, so I chose a show, which needs many technologies. Codex and Claude wrote the code. A person set the requirements and acceptance criteria.

## Where to start

| What it does | Code |
|---|---|
| Controls stage order, approvals and change detection | [`run_episode.py`](skills/produce-episode/scripts/run_episode.py) |
| Cancels an old approval when the content changes | `Run.refresh` in the same file |
| Picks stages that can run in parallel, based on free GPU and CPU | [`plan_parallel_work.py`](skills/produce-episode/scripts/plan_parallel_work.py) |
| Freezes the facts and keeps unverified ones out of later stages | [`validate_fact_freeze.py`](framework/runtime/validate_fact_freeze.py) |
| Checks the script against its sources | [`validate_script_production.py`](tools/script_checks/scripts/validate_script_production.py) |
| Matches line lengths across three languages | [`trilingual_timing.py`](tools/release_control/trilingual_timing.py) |
| Verifies cameras and renders only what is needed | [`camera_contract.py`](tools/camera_render/camera_contract.py) |
| Checks approvals before release and prevents duplicate posts | [`ledger.py`](tools/release_control/ledger.py) |
| Instructions for the AI (Japanese) | [`SKILL.md`](skills/produce-episode/SKILL.md) |

## Run it

You need Python 3.12. The showcase page uses only the standard library.

```
python -X utf8 showcase/server.py --open
```

The tests need a few more packages.

```
pip install -r requirements-dev.txt
python -X utf8 -m pytest
```

## Layout

```
framework/    Production states and fact freezing
skills/       Procedures for the AI and the stage runner
tools/        Script checks, render control, voice timing and release control
showcase/     Showcase page
```

## What is not included

- 3D models, voices, songs, videos, script-writing rules and service-specific posting code are left out. The repository therefore cannot produce an episode from start to finish.
- `SKILL.md` and `ledger.py` were condensed or rewritten for publication. Stage definitions still refer to modules that are not published.
- Figures on the showcase page were exported from private production records.
- Code comments and some documents are in Chinese.

## Rights

The code and images are published for viewing only. No permission to reuse them is granted.
