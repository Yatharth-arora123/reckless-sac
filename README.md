# Reckless-Sac

A **super-sacrificial** fork/mod of the [Reckless](https://github.com/codedeliveryservice/reckless) Rust chess engine, paired with a **BMW M-Sport / iDrive-styled Visual Hint Overlay** addon (`addon/visual_hint.py`) that scans any chessboard on your screen and draws anti-aliased move arrows without auto-moving.

---

## Features

### 1. Sacrificial Rust Engine (`reckless-sac.exe`)
* **New UCI Option — `SacrificeLevel` (`0`–`100`, default `100`):**
  * `0`: Standard Reckless (~3500 Elo).
  * `50–80`: Aggressive tactical play, hunting king-zone attacks while keeping ~3400+ Elo.
  * `100`: Maximum sacrificial chaos — actively looks for pawn, exchange, and piece sacrifices with attacking compensation (~2087 Elo vs. Stockfish 2500).
* **Evaluation & Search Tuning:**
  * King-zone attacker, exposed enemy pawn shield, and hanging-piece initiative bonuses in `src/evaluation.rs`.
  * Material-deficit discounting when attacking the enemy king.
  * Relaxed SEE pruning, Futility Pruning, LMP, and LMR on checks, captures, and king-zone attacks in `src/search.rs`, plus a root sacrifice bonus guarded by `!is_decisive(score)` so forced mates are never thrown away.
* **Syzygy Endgame Tablebase Support:** Built with `fathom` enabled (`SyzygyPath` UCI option).

### 2. Visual Hint Addon (`addon/visual_hint.py`)
* **Zero Auto-Move:** Purely visual overlay using Win32 `UpdateLayeredWindow` (`AC_SRC_ALPHA`) with 3× supersampled anti-aliased arrows.
* **Automatic Turn Tracking:** Compares consecutive board frames against legal chess moves so the arrow only appears on **your turn** (hides during the opponent's turn).
* **BMW M-Sport iDrive HUD:** Draggable dark-carbon control panel with live **`Sacrifice` (`0–100%`)**, **`Think Time` (`0.02s–5.00s`)**, **`Driver Side` (`White` / `Black` / `Auto`)**, and **`My Turn`** sync button.

---

## Quick Start (Windows Release)

1. Download **`Reckless-Sac-v0.1.0-win64.zip`** from the [Releases](https://github.com/Yatharth-arora123/reckless-sac/releases) page.
2. Load `reckless-sac.exe` into any UCI chess GUI (*En Croissant*, *BanksiaGUI*, *Arena*, *Cute Chess*), or run the visual hint overlay:
   ```bash
   pip install -r addon/requirements.txt
   python addon/visual_hint.py
   ```
   *(The visual hint overlay uses an ONNX chess board detector model and `reckless-sac.exe`; update the paths at the top of `addon/visual_hint.py` if you place them outside `D:\Chess`.)*

---

## Building from Source

```bash
cargo build --release --bin reckless
```
*(Requires Rust `1.88+` and `clang`/`libclang` for Syzygy `fathom` bindings, or pass `--no-default-features` to skip Syzygy.)*

---

## Credits
* Base engine: [codedeliveryservice/reckless](https://github.com/codedeliveryservice/reckless) (by Arseniy Surkov, Shahin M. Shahin, and Styx).
