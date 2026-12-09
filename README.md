# 3D Animator: local game-asset toolkit

**English** · [Русский](README.ru.md)

Pictures in, game-ready 3D for Godot 4 out: models, skeletons, animations, armour and clothes, materials, effects, dungeon kits. Everything runs on your own GPU, and 8 GB is enough. It ties Stable Fast 3D, Hunyuan3D-2, TRELLIS.2, Pixal3D and UniRig together with Blender and Godot, behind one interface in English and Russian.

> **A personal tool, shared as is.** It was built and tested on one machine (Windows 11, RTX 4060 Laptop 8 GB, 31 GB RAM). The installer sets it up on another one; where everything goes: [Paths](docs/GUIDE.md#paths).

![The main window: the chains of work on the left, the model in the middle, its clips on the right](docs/images/en/ui_main.jpg)

## What it does

| Section | What you get |
|---|---|
| **Models** | A picture or 1–4 views → a GLB with real scale, collision and an icon (SF3D, Hunyuan3D-2, TRELLIS.2, Pixal3D). Check it, bring it closer to its pictures, release it. Optional: **shape detail** (Direct3D-V3: rivets, mail, muscles, wood grain into the normal map at the same face count) and **new colour for a finished model**, rigged ones too (trellis2.c, a choice of variants; the skeleton, weights and clips stay). Mechanisms: 15 working units by seed (gears, chain, pistons, rotors, a gun's recoil, an energy core) with their own bones and clips |
| **Character** | A skeleton by landmarks or by UniRig, a face (mouth, eyelids, lip sync), hair, 12 own clips in the character's manner, Mixamo clips, a clip editor with fix layers (bones, IK of hands and feet), the shape by brushes (a nose, bumps, a finger's length), the Godot fitting room |
| **Equipment** | Armour, clothes, helmets, gloves, boots and belt items built on the character's own skin with sliders, or a ready GLB fitted on; a check in motion |
| **Creatures** | Skeletons by template (quadruped, dragon with wings, bird, snake, many legs: spiders, scorpions, beetles, centipedes), gaits, colour variants, eyes: plain or magic (glowing spheres in the sockets, pulsing in Godot). Robots: drone and turret templates, a mechanical rig (rigid plates cut along the model's grooves, a ball / hinge / sleeve in each joint or a narrow flexible band; the same for humanoid robots in Character → Skeleton), units put on their bones |
| **Environment** | Seamless surfaces, VFX flipbooks, dungeon kits, organic caves and multi-floor underground towns (into a slope or down from forest ground), destructible props, vegetation with wind |

One task queue for the GPU, undo and redo everywhere, deleting into the Recycle Bin.

![The wall guards: 28 goblin archers on two bodies, each in its own set from the equipment generator](docs/images/archer_guards.jpg)
*28 wall guards for the game: two goblin bodies, every set made from the equipment generator's pieces.*

## Requirements

- Windows 10/11 x64, an NVIDIA GPU with 8 GB VRAM, 32 GB RAM, the internet.
- Free disk: **about 80 GB** for the recommended set, **up to about 170 GB** with every optional engine (see [Disk space](#disk-space)).
- A Hugging Face account: the SF3D weights are gated.
- Everything else (Git, Miniconda, Node.js, VS 2022 Build Tools, Blender 5.2, Godot 4.7) the installer finds or installs through winget. No CUDA Toolkit in Windows: the CUDA compiler goes into the environments from conda.
- Optional: Codex CLI (a ChatGPT subscription) or an OpenRouter key for the reference pictures.

## Disk space

What the whole app takes with every download: the programs, the Python environments, the model weights. Measured on a clean install (2026-12-09).

| Part | Size | Where it goes |
|---|---|---|
| **Programs**: VS 2022 Build Tools with the Windows SDK ~6.5 GB, Miniconda ~2 GB, Blender 5.2 ~1 GB, Git, Node.js, Godot, F3D ~1 GB | **~10 GB** | mostly **C:** (Build Tools and Miniconda install there whatever the engines' folder) |
| **Base**: the sf3d environment 8 GB; Stable Fast 3D's weights 3.7 GB and the models it loads (DINOv2, CLIP) 1.7 GB; the interface's page | **~14 GB** | the engines' folder |
| **Face points** (MediaPipe) | **~1 GB** | the engines' folder |
| **Hunyuan3D-2**: environment 8 GB, shape and texture weights 18 GB | **~26 GB** | the engines' folder |
| **TRELLIS.2**: build 1 GB, weights 9.3 GB (detail 512 and the 1024 cascade) | **~10 GB** | the engines' folder |
| **UniRig**: environment 6 GB, weights 5.4 GB (downloaded on the first rig) | **~12 GB** | the engines' folder |
| Installation caches (pip, conda packages) | ~5 GB | the engines' folder; `pip-cache` and `pkgs` may be deleted afterwards |
| **The recommended set** (what install.bat ticks by default) | **~69 GB + 10 GB of programs ≈ 80 GB** | |
| *Optional:* trellis2.c (new colour for a finished model): build, TRELLIS.2-4B texturing weights, DINOv3 | ~6 GB | the engines' folder |
| *Optional:* Direct3D-V3 (shape detail, WSL) | ~20 GB | its own WSL disk in the engines' folder |
| *Optional:* Pixal3D (WSL): environment 12 GB, weights 19 GB (36 GB while they download), its own Linux disk 35 GB (3× faster start, may be skipped) | 31–66 GB | the engines' folder; Ubuntu itself (~3 GB) on C: |
| **Everything** | **≈ 170 GB** | |

On top of that: the models you make and the app's working files (`export`, `work`, the engines' `tmp`) grow with use, from a few GB to tens of GB.

## Install

1. Get the repository into a folder whose path has Latin letters only (spaces are fine):
   ```powershell
   git clone https://github.com/Sergeyspb-source/3d-animator.git
   ```
   or download the ZIP from GitHub and unpack it.
2. Double-click **`install.bat`**. It is a wizard:
   - **checks the computer** (Windows, the NVIDIA card and driver, memory) and installs the missing programs with winget;
   - asks for **the engines' folder** (Python environments, model weights, caches: a big disk, no spaces in the path) and the language;
   - lets you **pick the components** with their size and time (the base, Hunyuan3D-2, TRELLIS.2, UniRig, face points; Pixal3D, Direct3D-V3, trellis2.c are optional);
   - asks for a **Hugging Face token** and checks the account's access to the gated weights;
   - **installs** step by step with a log per step, the package versions pinned to the tested ones (`tool/install/locks`), the native parts built for your card;
   - **checks** at the end what works.

Run `install.bat` again any time: finished steps are skipped, so it resumes after an error and adds components; `install.bat -Check` only checks. The same steps by hand: [Installation](docs/GUIDE.md#installation).

> **Pixal3D is optional and needs WSL.** This engine gives the most exact shape from 4 views. It needs **WSL2** with Ubuntu (Linux inside Windows: `wsl --install -d Ubuntu` in an administrator PowerShell, then a restart) and about **36 GB of weights**; **everything else works without it**: the engine is then greyed out with «not installed: needs WSL, see the README». With WSL on, tick it in the installer; by hand: [5c. Pixal3D](docs/GUIDE.md#5c-pixal3d-optional-the-most-exact-shape-from-4-views). Its own Linux disk on the engines' drive (`pixal3d-ext4.ps1`, the installer runs it too) makes it start about 3 times faster (443 → 157 s for the first model).

> **Shape detail and new colour are optional too.** Direct3D-V3 («shape detail» after TRELLIS.2 / Pixal3D and in «Improve») needs **WSL2** and ~20 GB on a big disk. trellis2.c («Texture the finished model» in «Improve») is built from source with CUDA and needs ~6 GB of weights. Both use DINOv3, whose terms you accept on Hugging Face first (Meta approves by hand). Without them the buttons are greyed out with the reason: [5d](docs/GUIDE.md#5d-direct3d-v3-and-trellis2c-optional-shape-detail-and-new-colour).

## Run

Double-click `3d-animator.vbs` (or `3d-animator.bat` to see the console). The interface opens at `http://127.0.0.1:7890`. Batch runs and the command line: [Running](docs/GUIDE.md#running).

## More

- [The full guide](docs/GUIDE.md): every tool with screenshots, installation step by step, paths, repository layout.
- [Solved problems](docs/Solve%20problems/) and the [roadmap](docs/ROADMAP.md) (in Russian).

## Licences

This repository holds only the glue code. Each model keeps its own licence: check them before any commercial use.

- Stable Fast 3D: Stability AI Community License (free under USD 1M annual revenue).
- Hunyuan3D-2: Tencent Hunyuan 3D 2.0 Community License, **not licensed in the EU, the UK and South Korea**.
- TRELLIS.2, trellis.cpp, trellis2.c, Pixal3D, Direct3D-V3, UniRig: MIT. DINOv3 (used by TRELLIS.2, trellis2.c, Pixal3D and Direct3D-V3): Meta's DINOv3 License.
- Robust Weight Transfer (`tool/vendor/rwt`): GPL-3.0.

Details and links: [Third-party licences](docs/GUIDE.md#third-party-licences).
