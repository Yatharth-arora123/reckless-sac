import ctypes
from ctypes import wintypes
import math
import queue
import threading
import time
import tkinter as tk

import chess
import chess.engine
import mss
import numpy as np
import onnxruntime as ort
from PIL import Image, ImageDraw, ImageFont, ImageTk

MODEL_PATH = r"D:\Chess\tools\ChessPilot\chess_detection.onnx"
ENGINE_PATH = r"D:\Chess\reckless-sac.exe"
SYZYGY_PATH = r"D:\Chess\syzygy345"

START_BOARD_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"

CLASS_TO_FEN = {
    0: "p", 1: "r", 2: "n", 3: "b", 4: "q", 5: "k",
    6: "P", 7: "R", 8: "N", 9: "B", 10: "Q", 11: "K",
}

# Lichess-inspired Grandmaster Obsidian & Warm Gold Palette
BG_DARK = "#161512"
BG_CARD = "#21201d"
BG_ELEVATED = "#2b2925"
BG_TRACK = "#13120f"
BORDER_SUBTLE = "#3a3731"
TEXT_PRIMARY = "#f0ede6"
TEXT_MUTED = "#9e998e"
CHESS_GREEN = "#629924"
CHESS_GREEN_HOVER = "#4e7a1c"
CHESS_GOLD = "#d9a441"
CHESS_TEAL = "#1baca6"
CHESS_CRIMSON = "#dc4c3e"
CHESS_AMBER = "#e09f3e"

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


# --- Win32 per-pixel alpha layered window helpers ---
user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
dwmapi = ctypes.windll.dwmapi

WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_POPUP = 0x80000000
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
BI_RGB = 0
DIB_RGB_COLORS = 0


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class LayeredOverlay:
    """Click-through per-pixel alpha overlay using UpdateLayeredWindow."""

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        self.hwnd = user32.CreateWindowExW(
            ex_style, "Static", "RecklessOverlay", WS_POPUP,
            0, 0, width, height, 0, 0, 0, None
        )
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

    def clear(self):
        img = Image.new("RGBA", (self.width, self.height), (0, 0, 0, 0))
        self.update(img)

    def update(self, img: Image.Image):
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height), Image.BILINEAR)

        arr = np.asarray(img, dtype=np.uint16)
        alpha = arr[:, :, 3:4]
        premul = np.empty_like(arr, dtype=np.uint8)
        premul[:, :, 0] = ((arr[:, :, 2] * alpha[:, :, 0] + 127) // 255).astype(np.uint8)
        premul[:, :, 1] = ((arr[:, :, 1] * alpha[:, :, 0] + 127) // 255).astype(np.uint8)
        premul[:, :, 2] = ((arr[:, :, 0] * alpha[:, :, 0] + 127) // 255).astype(np.uint8)
        premul[:, :, 3] = alpha[:, :, 0].astype(np.uint8)
        raw_bytes = premul.tobytes()

        hdc_screen = user32.GetDC(0)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = self.width
        bmi.biHeight = -self.height
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB

        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
        old_bmp = gdi32.SelectObject(hdc_mem, hbmp)
        ctypes.memmove(bits_ptr, raw_bytes, len(raw_bytes))

        pt_dst = POINT(0, 0)
        pt_src = POINT(0, 0)
        sz = SIZE(self.width, self.height)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

        user32.UpdateLayeredWindow(
            self.hwnd, hdc_screen, ctypes.byref(pt_dst), ctypes.byref(sz),
            hdc_mem, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA
        )

        gdi32.SelectObject(hdc_mem, old_bmp)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)

    def destroy(self):
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None


def draw_chess_arrow_overlay(
    screen_w: int,
    screen_h: int,
    bbox: tuple[float, float, float, float],
    mv: chess.Move,
    san_text: str,
    flipped: bool,
    eval_text: str,
    is_sac_or_sharp: bool,
) -> Image.Image:
    """Render a 3x supersampled anti-aliased Grandmaster Chess style arrow + HUD pill."""
    bx1, by1, bx2, by2 = bbox
    bw = (bx2 - bx1) / 8.0
    bh = (by2 - by1) / 8.0

    pad = int(max(48, bw * 0.65))
    rx1 = max(0, int(bx1) - pad)
    ry1 = max(0, int(by1) - pad)
    rx2 = min(screen_w, int(bx2) + pad)
    ry2 = min(screen_h, int(by2) + pad)
    rw, rh = max(1, rx2 - rx1), max(1, ry2 - ry1)

    ss = 3
    hi = Image.new("RGBA", (rw * ss, rh * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi, "RGBA")

    def sq_rect(sq):
        f = chess.square_file(sq)
        r = chess.square_rank(sq)
        col = (7 - f) if flipped else f
        row = r if flipped else (7 - r)
        x1 = (bx1 - rx1 + col * bw) * ss
        y1 = (by1 - ry1 + row * bh) * ss
        return x1, y1, x1 + bw * ss, y1 + bh * ss

    fx1, fy1, fx2, fy2 = sq_rect(mv.from_square)
    tx1, ty1, tx2, ty2 = sq_rect(mv.to_square)
    fx, fy = (fx1 + fx2) / 2.0, (fy1 + fy2) / 2.0
    tx, ty = (tx1 + tx2) / 2.0, (ty1 + ty2) / 2.0

    if is_sac_or_sharp:
        arrow_rgba = (27, 172, 166, 205)
        arrow_outline = (14, 13, 10, 140)
        sq_from_rgba = (217, 164, 65, 90)
        sq_from_ring = (217, 164, 65, 195)
        sq_to_rgba = (27, 172, 166, 52)
        sq_to_ring = (27, 172, 166, 215)
        pill_accent = (27, 172, 166, 235)
        badge_bg = (15, 118, 110, 255)
        badge_txt = "!!"
    else:
        arrow_rgba = (98, 153, 36, 200)
        arrow_outline = (14, 13, 10, 135)
        sq_from_rgba = (217, 164, 65, 80)
        sq_from_ring = (217, 164, 65, 175)
        sq_to_rgba = (98, 153, 36, 60)
        sq_to_ring = (98, 153, 36, 215)
        pill_accent = (98, 153, 36, 235)
        badge_bg = (78, 122, 28, 255)
        badge_txt = "★"

    # Crisp square highlights + subtle inner border
    d.rectangle([fx1, fy1, fx2, fy2], fill=sq_from_rgba, outline=sq_from_ring, width=2 * ss)
    d.rectangle([tx1, ty1, tx2, ty2], fill=sq_to_rgba, outline=sq_to_ring, width=2 * ss)

    # Smooth vector arrow with exterior-only dark halo (never muddies translucent arrow fill)
    dx, dy = tx - fx, ty - fy
    dist = math.hypot(dx, dy)
    if dist > 1.0:
        ux, uy = dx / dist, dy / dist
        px, py = -uy, ux

        sw = bw * ss
        shaft_r = sw * 0.095
        head_w = sw * 0.215
        head_len = sw * 0.34
        notch = sw * 0.045

        sx = fx + ux * (sw * 0.12)
        sy = fy + uy * (sw * 0.12)
        ex = tx + ux * (sw * 0.02)
        ey = ty + uy * (sw * 0.02)
        bx = ex - ux * head_len
        by = ey - uy * head_len
        nx = bx + ux * notch
        ny = by + uy * notch

        poly = [
            (sx + px * shaft_r, sy + py * shaft_r),
            (nx + px * shaft_r, ny + py * shaft_r),
            (bx + px * head_w,  by + py * head_w),
            (ex,                ey),
            (bx - px * head_w,  by - py * head_w),
            (nx - px * shaft_r, ny - py * shaft_r),
            (sx - px * shaft_r, sy - py * shaft_r),
        ]

        halo_sr = shaft_r + 1.6 * ss
        halo_hw = head_w + 2.2 * ss
        halo_ex = ex + ux * (2.2 * ss)
        halo_ey = ey + uy * (2.2 * ss)
        halo_bx = bx - ux * (1.2 * ss)
        halo_by = by - uy * (1.2 * ss)
        halo_nx = nx - ux * (1.5 * ss)
        halo_ny = ny - uy * (1.5 * ss)
        halo_poly = [
            (sx + px * halo_sr, sy + py * halo_sr),
            (halo_nx + px * halo_sr, halo_ny + py * halo_sr),
            (halo_bx + px * halo_hw, halo_by + py * halo_hw),
            (halo_ex, halo_ey),
            (halo_bx - px * halo_hw, halo_by - py * halo_hw),
            (halo_nx - px * halo_sr, halo_ny - py * halo_sr),
            (sx - px * halo_sr, sy - py * halo_sr),
        ]

        halo_layer = Image.new("RGBA", hi.size, (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo_layer, "RGBA")
        hd.polygon(halo_poly, fill=arrow_outline)
        hd.ellipse([sx - halo_sr, sy - halo_sr, sx + halo_sr, sy + halo_sr], fill=arrow_outline)
        # Cut out exact arrow interior so halo stays strictly outside
        hd.polygon(poly, fill=(0, 0, 0, 0))
        hd.ellipse([sx - shaft_r, sy - shaft_r, sx + shaft_r, sy + shaft_r], fill=(0, 0, 0, 0))
        hi = Image.alpha_composite(hi, halo_layer)
        d = ImageDraw.Draw(hi, "RGBA")

        d.polygon(poly, fill=arrow_rgba)
        d.ellipse([sx - shaft_r, sy - shaft_r, sx + shaft_r, sy + shaft_r], fill=arrow_rgba)

    # Draw the floating pill container & badge at 3x supersampling for razor-sharp rounded corners
    try:
        font_b_1x = ImageFont.truetype("segoeuib.ttf", 13)
        font_r_1x = ImageFont.truetype("segoeui.ttf", 12)
    except Exception:
        font_b_1x = ImageFont.load_default()
        font_r_1x = font_b_1x

    tmp_draw = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tb_b = tmp_draw.textbbox((0, 0), badge_txt, font=font_b_1x, anchor="mm")
    tb_m = tmp_draw.textbbox((0, 0), san_text, font=font_b_1x, anchor="ls")
    tb_e = tmp_draw.textbbox((0, 0), eval_text, font=font_r_1x, anchor="ls")

    bw_pill_1x = max(22, (tb_b[2] - tb_b[0]) + 12)
    mw_1x = tb_m[2] - tb_m[0]
    ew_1x = tb_e[2] - tb_e[0]
    th_1x = max(tb_m[3] - tb_m[1], tb_e[3] - tb_e[1])

    pad_x = 9
    gap = 8
    pw_1x = 4 + bw_pill_1x + gap + mw_1x + gap + ew_1x + pad_x
    ph_1x = th_1x + 14

    px0_1x = int(bx1 - rx1)
    py0_1x = int(by1 - ry1) - ph_1x - 8
    if by1 - ph_1x - 8 < 0:
        py0_1x = int(by1 - ry1) + 8

    # Pill shadow + container + badge in 3x coords
    px0, py0, pw, ph = px0_1x * ss, py0_1x * ss, pw_1x * ss, ph_1x * ss
    bw_pill = bw_pill_1x * ss
    d.rounded_rectangle(
        [px0 + 2 * ss, py0 + 2 * ss, px0 + pw + 2 * ss, py0 + ph + 2 * ss],
        radius=8 * ss,
        fill=(0, 0, 0, 110),
    )
    d.rounded_rectangle(
        [px0, py0, px0 + pw, py0 + ph],
        radius=7 * ss,
        fill=(22, 21, 18, 240),
        outline=pill_accent,
        width=int(1.5 * ss),
    )
    badge_pad = 4 * ss
    d.rounded_rectangle(
        [px0 + badge_pad, py0 + badge_pad, px0 + badge_pad + bw_pill, py0 + ph - badge_pad],
        radius=4 * ss,
        fill=badge_bg,
    )

    # Downsample 3x -> 1x with LANCZOS for silky-smooth shapes & pill corners
    lo = hi.resize((rw, rh), Image.LANCZOS)

    # Draw crisp 1x text centered by true ink bounds on a shared baseline
    d1 = ImageDraw.Draw(lo, "RGBA")
    cy = py0_1x + ph_1x / 2.0
    badge_cx = px0_1x + 4 + bw_pill_1x / 2.0
    badge_cy = cy - (tb_b[1] + tb_b[3]) / 2.0
    d1.text((badge_cx, badge_cy), badge_txt, font=font_b_1x, fill=(255, 255, 255, 255), anchor="mm")

    base_y = cy - (tb_m[1] + tb_m[3]) / 2.0
    san_x = px0_1x + 4 + bw_pill_1x + gap
    eval_x = san_x + mw_1x + gap
    d1.text((san_x, base_y), san_text, font=font_b_1x, fill=(240, 237, 230, 255), anchor="ls")
    d1.text((eval_x, base_y), eval_text, font=font_r_1x, fill=(217, 164, 65, 255), anchor="ls")

    full = Image.new("RGBA", (screen_w, screen_h), (0, 0, 0, 0))
    full.paste(lo, (rx1, ry1))
    return full


def letterbox_640(img: Image.Image):
    w, h = img.size
    scale = min(640.0 / w, 640.0 / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = img.resize((nw, nh), Image.BILINEAR)
    canvas = Image.new("RGB", (640, 640), (114, 114, 114))
    pad_x = (640 - nw) // 2
    pad_y = (640 - nh) // 2
    canvas.paste(resized, (pad_x, pad_y))
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    arr = np.transpose(arr, (2, 0, 1))[None, ...]
    return arr, scale, pad_x, pad_y


def detect_board_grid(sess, img: Image.Image, side_mode: str):
    inp, scale, pad_x, pad_y = letterbox_640(img)
    out = sess.run(None, {"images": inp})[0][0]

    boards = []
    pieces = []
    for det in out:
        x1, y1, x2, y2, conf, cls_id = det
        cls_id = int(round(cls_id))
        if conf < 0.35:
            continue
        ox1 = (x1 - pad_x) / scale
        oy1 = (y1 - pad_y) / scale
        ox2 = (x2 - pad_x) / scale
        oy2 = (y2 - pad_y) / scale
        if cls_id == 12:
            boards.append((conf, ox1, oy1, ox2, oy2))
        elif cls_id in CLASS_TO_FEN:
            pieces.append((conf, cls_id, (ox1 + ox2) / 2.0, (oy1 + oy2) / 2.0))

    if not boards:
        return None, None, None

    boards.sort(reverse=True)
    _, bx1, by1, bx2, by2 = boards[0]
    bw = bx2 - bx1
    bh = by2 - by1
    if bw < 100 or bh < 100:
        return None, None, None

    grid = [[("", 0.0) for _ in range(8)] for _ in range(8)]
    for conf, cls_id, cx, cy in pieces:
        col = int((cx - bx1) / bw * 8.0)
        row = int((cy - by1) / bh * 8.0)
        if 0 <= col < 8 and 0 <= row < 8:
            if conf > grid[row][col][1]:
                grid[row][col] = (CLASS_TO_FEN[cls_id], conf)

    if side_mode == "Auto":
        white_rows = [r for r in range(8) for c in range(8) if grid[r][c][0] == "P"]
        black_rows = [r for r in range(8) for c in range(8) if grid[r][c][0] == "p"]
        if white_rows and black_rows:
            flipped = (sum(white_rows) / len(white_rows)) < (sum(black_rows) / len(black_rows))
        else:
            wk = [r for r in range(8) for c in range(8) if grid[r][c][0] == "K"]
            bk = [r for r in range(8) for c in range(8) if grid[r][c][0] == "k"]
            flipped = bool(wk and bk and wk[0] < bk[0])
    elif side_mode == "Black":
        flipped = True
    else:
        flipped = False

    fen_rows = []
    rows_iter = range(7, -1, -1) if flipped else range(8)
    cols_iter = list(range(7, -1, -1)) if flipped else list(range(8))

    for r in rows_iter:
        empty = 0
        row_str = ""
        for c in cols_iter:
            ch = grid[r][c][0]
            if ch == "":
                empty += 1
            else:
                if empty:
                    row_str += str(empty)
                    empty = 0
                row_str += ch
        if empty:
            row_str += str(empty)
        fen_rows.append(row_str)

    board_fen = "/".join(fen_rows)
    if "K" not in board_fen or "k" not in board_fen:
        return (bx1, by1, bx2, by2), None, flipped

    return (bx1, by1, bx2, by2), board_fen, flipped


def infer_castling(board: chess.Board) -> str:
    rights = ""
    if board.piece_at(chess.E1) == chess.Piece(chess.KING, chess.WHITE):
        if board.piece_at(chess.H1) == chess.Piece(chess.ROOK, chess.WHITE):
            rights += "K"
        if board.piece_at(chess.A1) == chess.Piece(chess.ROOK, chess.WHITE):
            rights += "Q"
    if board.piece_at(chess.E8) == chess.Piece(chess.KING, chess.BLACK):
        if board.piece_at(chess.H8) == chess.Piece(chess.ROOK, chess.BLACK):
            rights += "k"
        if board.piece_at(chess.A8) == chess.Piece(chess.ROOK, chess.BLACK):
            rights += "q"
    return rights or "-"


def infer_next_turn(prev_board_fen: str | None, new_board_fen: str, prev_turn: chess.Color) -> chess.Color | None:
    if new_board_fen == START_BOARD_FEN:
        return chess.WHITE
    if prev_board_fen is None:
        return None

    for candidate_turn in (prev_turn, not prev_turn):
        b = chess.Board()
        b.set_board_fen(prev_board_fen)
        b.turn = candidate_turn
        b.set_castling_fen(infer_castling(b))
        for mv in b.legal_moves:
            b.push(mv)
            res = b.board_fen()
            b.pop()
            if res == new_board_fen:
                return not candidate_turn
    return None


def sac_mode_label(val: int) -> tuple[str, str]:
    if val == 0:
        return f"{val}% · PURE", CHESS_GREEN
    if val < 50:
        return f"{val}% · SHARP", CHESS_GOLD
    if val < 85:
        return f"{val}% · TAL", CHESS_TEAL
    return f"{val}% · CHAOS", CHESS_CRIMSON


class ModernSlider(tk.Canvas):
    """Smooth custom Canvas slider with rounded track, active fill, and supersampled thumb."""

    _thumb_cache = {}

    def __init__(self, parent, from_: float, to: float, step: float, initial: float, fill_color: str, command):
        super().__init__(parent, height=22, bg=BG_CARD, highlightthickness=0, cursor="hand2")
        self.from_ = from_
        self.to = to
        self.step = step
        self.value = initial
        self.fill_color = fill_color
        self.command = command
        self.bind("<Configure>", lambda _e: self._redraw())
        self.bind("<Button-1>", self._on_mouse)
        self.bind("<B1-Motion>", self._on_mouse)

    def _get_thumb(self, color: str) -> ImageTk.PhotoImage:
        if color not in ModernSlider._thumb_cache:
            sz = 18
            ss = 4
            im = Image.new("RGBA", (sz * ss, sz * ss), (0, 0, 0, 0))
            dr = ImageDraw.Draw(im, "RGBA")
            c = sz * ss / 2.0
            r_outer = 6.8 * ss
            r_inner = 4.4 * ss
            dr.ellipse([c - r_outer - 1.5 * ss, c - r_outer - 1.5 * ss, c + r_outer + 1.5 * ss, c + r_outer + 1.5 * ss], fill=(0, 0, 0, 95))
            dr.ellipse([c - r_outer, c - r_outer, c + r_outer, c + r_outer], fill=color)
            dr.ellipse([c - r_inner, c - r_inner, c + r_inner, c + r_inner], fill=TEXT_PRIMARY)
            im_lo = im.resize((sz, sz), Image.LANCZOS)
            ModernSlider._thumb_cache[color] = ImageTk.PhotoImage(im_lo)
        return ModernSlider._thumb_cache[color]

    def set_fill_color(self, color: str):
        if color != self.fill_color:
            self.fill_color = color
            self._redraw()

    def _on_mouse(self, event):
        w = max(1, self.winfo_width())
        pad = 12
        usable = max(1, w - 2 * pad)
        frac = max(0.0, min(1.0, (event.x - pad) / usable))
        raw = self.from_ + frac * (self.to - self.from_)
        snapped = round((raw - self.from_) / self.step) * self.step + self.from_
        snapped = max(self.from_, min(self.to, snapped))
        if abs(snapped - self.value) > 1e-6:
            self.value = snapped
            self._redraw()
            if self.command:
                self.command(self.value)

    def _redraw(self):
        self.delete("all")
        w = max(40, self.winfo_width())
        h = max(20, self.winfo_height())
        cy = h / 2.0
        pad = 12
        x0, x1 = pad, w - pad
        frac = (self.value - self.from_) / max(1e-9, (self.to - self.from_))
        tx = x0 + frac * (x1 - x0)

        tr = 3
        self.create_line(x0, cy, x1, cy, fill=BG_TRACK, width=tr * 2, capstyle=tk.ROUND)
        if tx > x0 + 1:
            self.create_line(x0, cy, tx, cy, fill=self.fill_color, width=tr * 2, capstyle=tk.ROUND)

        thumb = self._get_thumb(self.fill_color)
        self.create_image(tx, cy, image=thumb)


class VisualHintApp:
    def __init__(self, preview_mode: bool = False):
        self.preview_mode = preview_mode
        self.root = tk.Tk()
        self.root.title("Reckless-Sac // Tactical HUD")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("+24+24")
        self.root.configure(bg=BORDER_SUBTLE)

        self.side_var = tk.StringVar(value="White")
        self.sac_val = 75
        self.time_val = 0.20
        self.paused = False
        self.force_my_turn = False
        self.running = True
        self.ui_queue = queue.Queue()

        shell = tk.Frame(self.root, bg=BG_DARK)
        shell.pack(fill="both", expand=True, padx=1, pady=1)

        # Status-reactive 3px top accent bar (Canvas guarantees exact 3px height)
        self.accent_bar = tk.Canvas(shell, bg=CHESS_GOLD, height=3, highlightthickness=0, bd=0)
        self.accent_bar.pack(fill="x", padx=0, pady=0)

        # Draggable Grandmaster header (2-row brand lockup so buttons never collide)
        header = tk.Frame(shell, bg=BG_DARK, cursor="fleur")
        header.pack(fill="x", padx=12, pady=(10, 8))
        header.bind("<ButtonPress-1>", self._start_drag)
        header.bind("<B1-Motion>", self._on_drag)

        brand_box = tk.Frame(header, bg=BG_DARK)
        brand_box.pack(side="left", padx=(0, 16))
        brand_box.bind("<ButtonPress-1>", self._start_drag)
        brand_box.bind("<B1-Motion>", self._on_drag)

        title_lbl = tk.Label(
            brand_box, text="RECKLESS-SAC", fg=TEXT_PRIMARY, bg=BG_DARK,
            font=("Segoe UI", 10, "bold")
        )
        title_lbl.pack(anchor="w")
        title_lbl.bind("<ButtonPress-1>", self._start_drag)
        title_lbl.bind("<B1-Motion>", self._on_drag)

        sub_lbl = tk.Label(
            brand_box, text="CHESS TACTICAL HUD", fg=CHESS_GOLD, bg=BG_DARK,
            font=("Segoe UI", 7, "bold")
        )
        sub_lbl.pack(anchor="w")
        sub_lbl.bind("<ButtonPress-1>", self._start_drag)
        sub_lbl.bind("<B1-Motion>", self._on_drag)

        close_btn = tk.Button(
            header, text="✕", command=self.on_close,
            bg=BG_ELEVATED, fg=TEXT_MUTED, activebackground=CHESS_CRIMSON, activeforeground="white",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=8, pady=4, cursor="hand2"
        )
        close_btn.pack(side="right")

        self.pause_btn = tk.Button(
            header, text="PAUSE", command=self.toggle_pause,
            bg=BG_ELEVATED, fg=TEXT_PRIMARY, activebackground=BORDER_SUBTLE, activeforeground="white",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=10, pady=4, cursor="hand2"
        )
        self.pause_btn.pack(side="right", padx=(0, 6))

        tk.Button(
            header, text="MY TURN", command=self.trigger_my_turn,
            bg=CHESS_GREEN, fg="white", activebackground=CHESS_GREEN_HOVER, activeforeground="white",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=10, pady=4, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

        # Perspective selector card (symmetric margins + unified segmented pill)
        card1 = tk.Frame(shell, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        card1.pack(fill="x", padx=12, pady=(0, 8))

        tk.Label(
            card1, text="PLAYING AS", fg=TEXT_MUTED, bg=BG_CARD,
            font=("Segoe UI", 8, "bold")
        ).pack(side="left", padx=(10, 10), pady=8)

        seg_wrap = tk.Frame(card1, bg=BG_TRACK, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        seg_wrap.pack(side="right", padx=(0, 10), pady=6)

        self.side_buttons = {}
        labels = {"White": "WHITE", "Black": "BLACK", "Auto": "AUTO"}
        for mode in ("White", "Black", "Auto"):
            btn = tk.Button(
                seg_wrap, text=labels[mode], command=lambda m=mode: self._set_side(m),
                relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=12, pady=3, cursor="hand2"
            )
            btn.pack(side="left", padx=2, pady=2)
            self.side_buttons[mode] = btn
        self._refresh_side_buttons()

        # Engine Tuning Card (custom modern sliders)
        card2 = tk.Frame(shell, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        card2.pack(fill="x", padx=12, pady=(0, 8))

        r1 = tk.Frame(card2, bg=BG_CARD)
        r1.pack(fill="x", padx=10, pady=(8, 3))
        tk.Label(r1, text="SACRIFICE", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=10, anchor="w").pack(side="left")
        init_txt, init_col = sac_mode_label(self.sac_val)
        self.sac_val_lbl = tk.Label(r1, text=init_txt, fg=init_col, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=12, anchor="e")
        self.sac_val_lbl.pack(side="right")
        self.sac_slider = ModernSlider(
            r1, from_=0, to=100, step=1, initial=self.sac_val, fill_color=init_col, command=self._on_sac_slide
        )
        self.sac_slider.pack(side="left", fill="x", expand=True, padx=6)

        r2 = tk.Frame(card2, bg=BG_CARD)
        r2.pack(fill="x", padx=10, pady=(3, 8))
        tk.Label(r2, text="THINK TIME", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=10, anchor="w").pack(side="left")
        self.time_val_lbl = tk.Label(r2, text="0.20s", fg=CHESS_GOLD, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=12, anchor="e")
        self.time_val_lbl.pack(side="right")
        self.time_slider = ModernSlider(
            r2, from_=0.02, to=5.0, step=0.02, initial=self.time_val, fill_color=CHESS_GOLD, command=self._on_time_slide
        )
        self.time_slider.pack(side="left", fill="x", expand=True, padx=6)

        # Live Eval Bar + Move Telemetry Card
        footer = tk.Frame(shell, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        footer.pack(fill="x", padx=12, pady=(0, 12))

        top_f = tk.Frame(footer, bg=BG_CARD)
        top_f.pack(fill="x", padx=10, pady=(7, 5))
        self.status_dot = tk.Label(top_f, text="●", fg=CHESS_AMBER, bg=BG_CARD, font=("Segoe UI", 10))
        self.status_dot.pack(side="left", padx=(0, 6))
        self.status_lbl = tk.Label(
            top_f, text="Scanning screen for chessboard...", fg=TEXT_MUTED, bg=BG_CARD,
            font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self.eval_lbl = tk.Label(
            top_f, text="0.00", fg=TEXT_PRIMARY, bg=BG_ELEVATED,
            font=("Consolas", 9, "bold"), padx=8, pady=2
        )
        self.eval_lbl.pack(side="right")

        # High-contrast White/Black Eval Bar with 50% midpoint tick
        self.eval_bar = tk.Canvas(
            footer, height=8, bg="#0d0c0a",
            highlightbackground=BORDER_SUBTLE, highlightthickness=1
        )
        self.eval_bar.pack(fill="x", padx=10, pady=(0, 8))
        self.eval_fill = self.eval_bar.create_rectangle(0, 0, 190, 8, fill=TEXT_PRIMARY, width=0)
        self.eval_mid = self.eval_bar.create_line(190, 0, 190, 8, fill="#161512", width=2)

        # Fit exact window size cleanly
        self.root.update_idletasks()
        req_w = max(410, self.root.winfo_reqwidth())
        req_h = self.root.winfo_reqheight()
        self.root.geometry(f"{req_w}x{req_h}+24+24")
        self.root.update_idletasks()

        self.screen_w = self.root.winfo_screenwidth()
        self.screen_h = self.root.winfo_screenheight()
        self.overlay = None if preview_mode else LayeredOverlay(self.screen_w, self.screen_h)
        self.last_drawn_key = None

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        if not preview_mode:
            threading.Thread(target=self.worker, daemon=True).start()
            self.poll_ui()

    def _on_sac_slide(self, v: float):
        self.sac_val = int(round(v))
        txt, col = sac_mode_label(self.sac_val)
        self.sac_val_lbl.config(text=txt, fg=col)
        self.sac_slider.set_fill_color(col)

    def _on_time_slide(self, v: float):
        self.time_val = float(v)
        self.time_val_lbl.config(text=f"{self.time_val:.2f}s")

    def _update_eval_bar(self, wp_frac: float):
        w = max(1, self.eval_bar.winfo_width())
        if w <= 1:
            w = 380
        fill_w = int(round(w * max(0.05, min(0.95, wp_frac))))
        mid_x = w // 2
        self.eval_bar.coords(self.eval_fill, 0, 0, fill_w, 8)
        tick_col = "#161512" if wp_frac >= 0.5 else CHESS_GOLD
        self.eval_bar.coords(self.eval_mid, mid_x, 0, mid_x, 8)
        self.eval_bar.itemconfig(self.eval_mid, fill=tick_col)

    def _start_drag(self, event):
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()

    def _on_drag(self, event):
        x = event.x_root - self._drag_x
        y = event.y_root - self._drag_y
        self.root.geometry(f"+{x}+{y}")

    def _set_side(self, mode: str):
        self.side_var.set(mode)
        self._refresh_side_buttons()

    def _refresh_side_buttons(self):
        cur = self.side_var.get()
        for mode, btn in self.side_buttons.items():
            if mode == cur:
                btn.config(bg=CHESS_GOLD, fg="#161512")
            else:
                btn.config(bg=BG_TRACK, fg=TEXT_MUTED)

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_btn.config(
            text="RESUME" if self.paused else "PAUSE",
            bg=CHESS_CRIMSON if self.paused else BG_ELEVATED
        )
        if self.paused:
            if self.overlay:
                self.overlay.clear()
            self.last_drawn_key = None
            self.accent_bar.config(bg=CHESS_CRIMSON)
            self.status_dot.config(fg=CHESS_CRIMSON)
            self.status_lbl.config(text="Paused", fg=TEXT_MUTED)

    def trigger_my_turn(self):
        self.force_my_turn = True

    def on_close(self):
        self.running = False
        if self.overlay:
            self.overlay.destroy()
        self.root.destroy()

    def worker(self):
        sess = ort.InferenceSession(MODEL_PATH, providers=["CPUExecutionProvider"])
        engine = chess.engine.SimpleEngine.popen_uci(ENGINE_PATH)
        engine.configure({
            "Hash": 128,
            "Threads": 4,
            "SyzygyPath": SYZYGY_PATH,
            "SacrificeLevel": self.sac_val,
        })

        stable_board_fen = None
        pending_board_fen = None
        pending_count = 0
        current_turn = chess.WHITE

        last_analyzed_key = None
        last_sac = self.sac_val
        last_move = None
        last_san = ""
        last_eval = ""
        last_wp = 0.5
        last_sharp = False
        last_eval_sign = 0

        with mss.mss() as sct:
            mon = sct.monitors[1]
            while self.running:
                if self.paused:
                    time.sleep(0.25)
                    continue

                cur_sac = self.sac_val
                if cur_sac != last_sac:
                    engine.configure({"SacrificeLevel": cur_sac})
                    last_sac = cur_sac
                    last_analyzed_key = None

                raw = sct.grab(mon)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                bbox, board_fen, flipped = detect_board_grid(sess, img, self.side_var.get())

                if bbox is None:
                    self.ui_queue.put(("no_board", None, None, "", None, "", 0.5, False, 0))
                    time.sleep(0.4)
                    continue

                if board_fen is None:
                    self.ui_queue.put(("bad_fen", bbox, None, "", None, "", 0.5, False, 0))
                    time.sleep(0.3)
                    continue

                if board_fen != stable_board_fen:
                    if board_fen == pending_board_fen:
                        pending_count += 1
                    else:
                        pending_board_fen = board_fen
                        pending_count = 1

                    if pending_count < 2 and stable_board_fen is not None:
                        time.sleep(0.15)
                        continue

                    inferred = infer_next_turn(stable_board_fen, board_fen, current_turn)
                    if inferred is not None:
                        current_turn = inferred
                    elif board_fen == START_BOARD_FEN:
                        current_turn = chess.WHITE
                    else:
                        current_turn = chess.BLACK if flipped else chess.WHITE

                    stable_board_fen = board_fen
                    pending_board_fen = None
                    pending_count = 0
                    last_move = None

                my_color = chess.BLACK if flipped else chess.WHITE
                if self.force_my_turn:
                    current_turn = my_color
                    self.force_my_turn = False
                    last_analyzed_key = None

                if current_turn != my_color:
                    self.ui_queue.put(("opp_turn", bbox, None, "", flipped, "", 0.5, False, 0))
                    time.sleep(0.25)
                    continue

                key = (stable_board_fen, current_turn, cur_sac)
                if key != last_analyzed_key:
                    try:
                        board = chess.Board()
                        board.set_board_fen(stable_board_fen)
                        board.turn = current_turn
                        board.set_castling_fen(infer_castling(board))
                        if board.is_valid():
                            think_s = max(0.01, self.time_val)
                            info = engine.analyse(board, chess.engine.Limit(time=think_s))
                            pv = info.get("pv", [])
                            if pv:
                                last_move = pv[0]
                                last_san = board.san(last_move)
                                last_sharp = board.is_capture(last_move) or board.gives_check(last_move) or cur_sac >= 60
                                sc_white = info["score"].white()
                                sc_pov = info["score"].pov(board.turn)
                                if sc_pov.is_mate():
                                    m = sc_pov.mate() or 0
                                    last_eval = f"M{m}"
                                    last_eval_sign = 1 if m > 0 else -1
                                    last_wp = 0.95 if (sc_white.mate() or 0) > 0 else 0.05
                                else:
                                    cp_pov = sc_pov.score() or 0
                                    cp_w = sc_white.score() or 0
                                    last_eval = f"{cp_pov / 100.0:+.2f}"
                                    last_eval_sign = 1 if cp_pov > 40 else (-1 if cp_pov < -40 else 0)
                                    last_wp = 1.0 / (1.0 + math.exp(-0.004 * cp_w))
                                last_analyzed_key = key
                            else:
                                last_move = None
                        else:
                            last_move = None
                    except Exception:
                        last_move = None

                if last_move is not None:
                    self.ui_queue.put(("arrow", bbox, last_move, last_san, flipped, last_eval, last_wp, last_sharp, last_eval_sign))
                else:
                    self.ui_queue.put(("bad_fen", bbox, None, "", None, "", 0.5, False, 0))

                time.sleep(0.2)

        try:
            engine.quit()
        except Exception:
            pass

    def poll_ui(self):
        try:
            while True:
                kind, bbox, mv, san, flipped, ev, wp, sharp, sign = self.ui_queue.get_nowait()
                if self.paused:
                    continue
                if kind == "no_board":
                    if self.last_drawn_key != "none":
                        self.overlay.clear()
                        self.last_drawn_key = "none"
                    self.accent_bar.config(bg=CHESS_GOLD)
                    self.status_dot.config(fg=CHESS_AMBER)
                    self.status_lbl.config(text="No chessboard on screen", fg=TEXT_MUTED)
                    self.eval_lbl.config(text="--", fg=TEXT_MUTED)
                elif kind == "bad_fen":
                    if self.last_drawn_key != "none":
                        self.overlay.clear()
                        self.last_drawn_key = "none"
                    self.accent_bar.config(bg=CHESS_AMBER)
                    self.status_dot.config(fg=CHESS_AMBER)
                    self.status_lbl.config(text="Syncing board position...", fg=CHESS_AMBER)
                elif kind == "opp_turn":
                    if self.last_drawn_key != "none":
                        self.overlay.clear()
                        self.last_drawn_key = "none"
                    self.accent_bar.config(bg=CHESS_GOLD)
                    self.status_dot.config(fg=CHESS_GOLD)
                    self.status_lbl.config(text="Opponent's turn...", fg=TEXT_MUTED)
                elif kind == "arrow":
                    draw_key = (tuple(round(x, 1) for x in bbox), mv.uci(), flipped, ev, sharp)
                    if draw_key != self.last_drawn_key:
                        img = draw_chess_arrow_overlay(self.screen_w, self.screen_h, bbox, mv, san, flipped, ev, sharp)
                        self.overlay.update(img)
                        self.last_drawn_key = draw_key
                    accent = CHESS_TEAL if sharp else CHESS_GREEN
                    self.accent_bar.config(bg=accent)
                    self.status_dot.config(fg=accent)
                    tag = "!!" if sharp else ""
                    self.status_lbl.config(text=f"Best: {san}{tag}", fg=TEXT_PRIMARY)
                    ev_col = CHESS_TEAL if sign > 0 else (CHESS_CRIMSON if sign < 0 else TEXT_MUTED)
                    self.eval_lbl.config(text=ev, fg=ev_col)
                    self._update_eval_bar(wp)
        except queue.Empty:
            pass

        if self.running:
            self.root.after(60, self.poll_ui)


if __name__ == "__main__":
    VisualHintApp().root.mainloop()
