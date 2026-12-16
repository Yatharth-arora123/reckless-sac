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
from PIL import Image, ImageDraw, ImageFont

MODEL_PATH = r"D:\Chess\tools\ChessPilot\chess_detection.onnx"
ENGINE_PATH = r"D:\Chess\reckless-sac.exe"
SYZYGY_PATH = r"D:\Chess\syzygy345"

START_BOARD_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"

CLASS_TO_FEN = {
    0: "p", 1: "r", 2: "n", 3: "b", 4: "q", 5: "k",
    6: "P", 7: "R", 8: "N", 9: "B", 10: "Q", 11: "K",
}

# BMW M-Performance Palette
BG_DARK = "#0b0d12"
BG_CARD = "#131722"
BG_ELEVATED = "#1c2230"
BORDER_SUBTLE = "#262e40"
TEXT_PRIMARY = "#f3f6fc"
TEXT_MUTED = "#8c98b0"
BMW_BLUE = "#1c69d4"
BMW_DARK_BLUE = "#0a3678"
BMW_M_RED = "#e1251b"
BMW_CYAN = "#38bdf8"
STATUS_GREEN = "#34d399"
STATUS_AMBER = "#fbbf24"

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
    flipped: bool,
    eval_text: str,
    is_sac_or_sharp: bool,
) -> Image.Image:
    """Render a 3x supersampled anti-aliased BMW M-Performance style arrow."""
    bx1, by1, bx2, by2 = bbox
    bw = (bx2 - bx1) / 8.0
    bh = (by2 - by1) / 8.0

    pad = int(max(44, bw * 0.6))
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

    # BMW M-Red for sharp/sacrificial moves, BMW M-Blue for positional moves
    if is_sac_or_sharp:
        arrow_rgba = (225, 37, 27, 195)
        sq_from_rgba = (28, 105, 212, 48)
        sq_to_rgba = (225, 37, 27, 68)
    else:
        arrow_rgba = (28, 105, 212, 195)
        sq_from_rgba = (28, 105, 212, 45)
        sq_to_rgba = (56, 189, 248, 65)

    d.rectangle([fx1, fy1, fx2, fy2], fill=sq_from_rgba)
    d.rectangle([tx1, ty1, tx2, ty2], fill=sq_to_rgba)

    dx, dy = tx - fx, ty - fy
    dist = math.hypot(dx, dy)
    if dist > 1.0:
        ux, uy = dx / dist, dy / dist
        px, py = -uy, ux

        sw = bw * ss
        shaft_r = sw * 0.095
        head_w = sw * 0.24
        head_len = sw * 0.36

        sx = fx + ux * (sw * 0.12)
        sy = fy + uy * (sw * 0.12)
        ex = tx - ux * (sw * 0.04)
        ey = ty - uy * (sw * 0.04)
        bx = ex - ux * head_len
        by = ey - uy * head_len

        poly = [
            (sx + px * shaft_r, sy + py * shaft_r),
            (bx + px * shaft_r, by + py * shaft_r),
            (bx + px * head_w,  by + py * head_w),
            (ex,                ey),
            (bx - px * head_w,  by - py * head_w),
            (bx - px * shaft_r, by - py * shaft_r),
            (sx - px * shaft_r, sy - py * shaft_r),
        ]
        d.polygon(poly, fill=arrow_rgba)
        d.ellipse([sx - shaft_r, sy - shaft_r, sx + shaft_r, sy + shaft_r], fill=arrow_rgba)

    lo = hi.resize((rw, rh), Image.LANCZOS)

    # BMW M-Performance HUD pill above board
    d1 = ImageDraw.Draw(lo, "RGBA")
    try:
        font = ImageFont.truetype("segoeuib.ttf", 12)
    except Exception:
        font = ImageFont.load_default()

    label = f"M-SPORT  |  {mv.uci().upper()}   {eval_text}"
    tb = d1.textbbox((0, 0), label, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    px0 = int(bx1 - rx1)
    py0 = max(4, int(by1 - ry1) - th - 16)
    pw = tw + 26
    ph = th + 12

    d1.rounded_rectangle(
        [px0, py0, px0 + pw, py0 + ph],
        radius=6,
        fill=(11, 13, 18, 232),
        outline=(38, 46, 64, 255),
        width=1,
    )
    # Tri-color M stripe on left edge of pill
    d1.rectangle([px0 + 4, py0 + 4, px0 + 7, py0 + ph - 4], fill=(28, 105, 212, 255))
    d1.rectangle([px0 + 7, py0 + 4, px0 + 10, py0 + ph - 4], fill=(10, 54, 120, 255))
    d1.rectangle([px0 + 10, py0 + 4, px0 + 13, py0 + ph - 4], fill=(225, 37, 27, 255))

    d1.text((px0 + 19, py0 + 5), label, font=font, fill=(243, 246, 252, 255))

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


class VisualHintApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("BMW M-Sport // Reckless-Sac")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.geometry("390x235+24+24")
        self.root.configure(bg=BORDER_SUBTLE)

        self.side_var = tk.StringVar(value="White")
        self.sac_var = tk.IntVar(value=75)
        self.time_var = tk.DoubleVar(value=0.2)
        self.paused = False
        self.force_my_turn = False
        self.running = True
        self.ui_queue = queue.Queue()

        # Inner shell with 1px hairline border
        shell = tk.Frame(self.root, bg=BG_DARK)
        shell.pack(fill="both", expand=True, padx=1, pady=1)

        # Signature BMW M-Performance tri-color stripe
        stripe = tk.Frame(shell, bg=BG_DARK, height=4)
        stripe.pack(fill="x")
        stripe.pack_propagate(False)
        for color in (BMW_BLUE, BMW_DARK_BLUE, BMW_M_RED):
            tk.Frame(stripe, bg=color).pack(side="left", fill="both", expand=True)

        # Draggable iDrive header bar
        header = tk.Frame(shell, bg=BG_DARK, cursor="fleur")
        header.pack(fill="x", padx=14, pady=(10, 8))
        header.bind("<ButtonPress-1>", self._start_drag)
        header.bind("<B1-Motion>", self._on_drag)

        brand = tk.Label(
            header, text="M  RECKLESS-SAC", fg=TEXT_PRIMARY, bg=BG_DARK,
            font=("Segoe UI", 11, "bold")
        )
        brand.pack(side="left")
        brand.bind("<ButtonPress-1>", self._start_drag)
        brand.bind("<B1-Motion>", self._on_drag)

        tk.Label(
            header, text="iDRIVE HUD", fg=BMW_CYAN, bg=BG_DARK,
            font=("Segoe UI", 8, "bold")
        ).pack(side="left", padx=(8, 0), pady=(2, 0))

        tk.Button(
            header, text="✕", command=self.on_close,
            bg=BG_DARK, fg=TEXT_MUTED, activebackground=BMW_M_RED, activeforeground="white",
            relief="flat", bd=0, font=("Segoe UI", 10, "bold"), padx=6, cursor="hand2"
        ).pack(side="right")

        self.pause_btn = tk.Button(
            header, text="PAUSE", command=self.toggle_pause,
            bg=BG_ELEVATED, fg=TEXT_PRIMARY, activebackground=BORDER_SUBTLE, activeforeground="white",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=10, pady=3, cursor="hand2"
        )
        self.pause_btn.pack(side="right", padx=(0, 6))

        tk.Button(
            header, text="MY TURN", command=self.trigger_my_turn,
            bg=BMW_BLUE, fg="white", activebackground=BMW_DARK_BLUE, activeforeground="white",
            relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=10, pady=3, cursor="hand2"
        ).pack(side="right", padx=(0, 6))

        # Perspective selector card
        card1 = tk.Frame(shell, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        card1.pack(fill="x", padx=14, pady=(0, 8))

        tk.Label(
            card1, text="DRIVER SIDE", fg=TEXT_MUTED, bg=BG_CARD,
            font=("Segoe UI", 8, "bold")
        ).pack(side="left", padx=(10, 8), pady=7)

        self.side_buttons = {}
        for mode in ("White", "Black", "Auto"):
            btn = tk.Button(
                card1, text=mode.upper(), command=lambda m=mode: self._set_side(m),
                relief="flat", bd=0, font=("Segoe UI", 8, "bold"), padx=12, pady=3, cursor="hand2"
            )
            btn.pack(side="left", padx=3, pady=5)
            self.side_buttons[mode] = btn
        self._refresh_side_buttons()

        # Performance tuning card (SacLevel + Think Time)
        card2 = tk.Frame(shell, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        card2.pack(fill="x", padx=14, pady=(0, 8))

        # Row 1: SacLevel
        r1 = tk.Frame(card2, bg=BG_CARD)
        r1.pack(fill="x", padx=10, pady=(7, 2))
        tk.Label(r1, text="SACRIFICE", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=10, anchor="w").pack(side="left")
        self.sac_val_lbl = tk.Label(r1, text="75%", fg=BMW_M_RED, bg=BG_CARD, font=("Segoe UI", 9, "bold"), width=5, anchor="e")
        self.sac_val_lbl.pack(side="right")
        tk.Scale(
            r1, from_=0, to=100, orient="horizontal", variable=self.sac_var,
            command=lambda v: self.sac_val_lbl.config(text=f"{int(float(v))}%"),
            bg=BG_CARD, fg=TEXT_PRIMARY, activebackground=BMW_M_RED,
            highlightthickness=0, troughcolor=BG_ELEVATED, sliderrelief="flat",
            showvalue=False, length=210, width=10
        ).pack(side="left", fill="x", expand=True, padx=6)

        # Row 2: Think Time
        r2 = tk.Frame(card2, bg=BG_CARD)
        r2.pack(fill="x", padx=10, pady=(2, 7))
        tk.Label(r2, text="THINK TIME", fg=TEXT_MUTED, bg=BG_CARD, font=("Segoe UI", 8, "bold"), width=10, anchor="w").pack(side="left")
        self.time_val_lbl = tk.Label(r2, text="0.20s", fg=BMW_CYAN, bg=BG_CARD, font=("Segoe UI", 9, "bold"), width=5, anchor="e")
        self.time_val_lbl.pack(side="right")
        tk.Scale(
            r2, from_=0.02, to=5.0, resolution=0.02, orient="horizontal", variable=self.time_var,
            command=lambda v: self.time_val_lbl.config(text=f"{float(v):.2f}s"),
            bg=BG_CARD, fg=TEXT_PRIMARY, activebackground=BMW_BLUE,
            highlightthickness=0, troughcolor=BG_ELEVATED, sliderrelief="flat",
            showvalue=False, length=210, width=10
        ).pack(side="left", fill="x", expand=True, padx=6)

        # Telemetry status footer
        footer = tk.Frame(shell, bg=BG_CARD, highlightbackground=BORDER_SUBTLE, highlightthickness=1)
        footer.pack(fill="x", padx=14, pady=(0, 12))
        self.status_dot = tk.Label(footer, text="●", fg=STATUS_AMBER, bg=BG_CARD, font=("Segoe UI", 10))
        self.status_dot.pack(side="left", padx=(10, 4), pady=6)
        self.status_lbl = tk.Label(
            footer, text="SCANNING FOR CHESSBOARD...", fg=TEXT_PRIMARY, bg=BG_CARD,
            font=("Segoe UI", 9, "bold"), anchor="w"
        )
        self.status_lbl.pack(side="left", fill="x", expand=True, padx=(2, 10), pady=6)

        self.screen_w = self.root.winfo_screenwidth()
        self.screen_h = self.root.winfo_screenheight()
        self.overlay = LayeredOverlay(self.screen_w, self.screen_h)
        self.last_drawn_key = None

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        threading.Thread(target=self.worker, daemon=True).start()
        self.poll_ui()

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
                btn.config(bg=BMW_BLUE, fg="white")
            else:
                btn.config(bg=BG_ELEVATED, fg=TEXT_MUTED)

    def toggle_pause(self):
        self.paused = not self.paused
        self.pause_btn.config(
            text="RESUME" if self.paused else "PAUSE",
            bg=BMW_M_RED if self.paused else BG_ELEVATED
        )
        if self.paused:
            self.overlay.clear()
            self.last_drawn_key = None
            self.status_dot.config(fg=BMW_M_RED)
            self.status_lbl.config(text="STANDBY // PAUSED", fg=TEXT_MUTED)

    def trigger_my_turn(self):
        self.force_my_turn = True

    def on_close(self):
        self.running = False
        self.overlay.destroy()
        self.root.destroy()

    def worker(self):
        sess = ort.InferenceSession(MODEL_PATH, providers=["CPUExecutionProvider"])
        engine = chess.engine.SimpleEngine.popen_uci(ENGINE_PATH)
        engine.configure({
            "Hash": 128,
            "Threads": 4,
            "SyzygyPath": SYZYGY_PATH,
            "SacrificeLevel": int(self.sac_var.get()),
        })

        stable_board_fen = None
        pending_board_fen = None
        pending_count = 0
        current_turn = chess.WHITE

        last_analyzed_key = None
        last_sac = int(self.sac_var.get())
        last_move = None
        last_eval = ""
        last_sharp = False

        with mss.mss() as sct:
            mon = sct.monitors[1]
            while self.running:
                if self.paused:
                    time.sleep(0.25)
                    continue

                cur_sac = int(self.sac_var.get())
                if cur_sac != last_sac:
                    engine.configure({"SacrificeLevel": cur_sac})
                    last_sac = cur_sac
                    last_analyzed_key = None

                raw = sct.grab(mon)
                img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
                bbox, board_fen, flipped = detect_board_grid(sess, img, self.side_var.get())

                if bbox is None:
                    self.ui_queue.put(("no_board", None, None, None, None, False))
                    time.sleep(0.4)
                    continue

                if board_fen is None:
                    self.ui_queue.put(("bad_fen", bbox, None, None, None, False))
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
                    self.ui_queue.put(("opp_turn", bbox, None, flipped, None, False))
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
                            think_s = max(0.01, float(self.time_var.get()))
                            info = engine.analyse(board, chess.engine.Limit(time=think_s))
                            pv = info.get("pv", [])
                            if pv:
                                last_move = pv[0]
                                last_sharp = board.is_capture(last_move) or board.gives_check(last_move) or cur_sac >= 60
                                sc = info["score"].pov(board.turn)
                                last_eval = f"M{sc.mate()}" if sc.is_mate() else f"{sc.score() / 100.0:+.2f}"
                                last_analyzed_key = key
                            else:
                                last_move = None
                        else:
                            last_move = None
                    except Exception:
                        last_move = None

                if last_move is not None:
                    self.ui_queue.put(("arrow", bbox, last_move, flipped, last_eval, last_sharp))
                else:
                    self.ui_queue.put(("bad_fen", bbox, None, None, None, False))

                time.sleep(0.2)

        try:
            engine.quit()
        except Exception:
            pass

    def poll_ui(self):
        try:
            while True:
                kind, bbox, mv, flipped, ev, sharp = self.ui_queue.get_nowait()
                if self.paused:
                    continue
                if kind == "no_board":
                    if self.last_drawn_key != "none":
                        self.overlay.clear()
                        self.last_drawn_key = "none"
                    self.status_dot.config(fg=STATUS_AMBER)
                    self.status_lbl.config(text="NO CHESSBOARD DETECTED", fg=TEXT_MUTED)
                elif kind == "bad_fen":
                    if self.last_drawn_key != "none":
                        self.overlay.clear()
                        self.last_drawn_key = "none"
                    self.status_dot.config(fg=STATUS_AMBER)
                    self.status_lbl.config(text="ACQUIRING BOARD LOCK...", fg=STATUS_AMBER)
                elif kind == "opp_turn":
                    if self.last_drawn_key != "none":
                        self.overlay.clear()
                        self.last_drawn_key = "none"
                    self.status_dot.config(fg=BMW_BLUE)
                    self.status_lbl.config(text="OPPONENT TURN // STANDBY", fg=TEXT_MUTED)
                elif kind == "arrow":
                    draw_key = (tuple(round(x, 1) for x in bbox), mv.uci(), flipped, ev, sharp)
                    if draw_key != self.last_drawn_key:
                        img = draw_chess_arrow_overlay(self.screen_w, self.screen_h, bbox, mv, flipped, ev, sharp)
                        self.overlay.update(img)
                        self.last_drawn_key = draw_key
                    self.status_dot.config(fg=BMW_M_RED if sharp else STATUS_GREEN)
                    self.status_lbl.config(text=f"TARGET: {mv.uci().upper()}   |   EVAL: {ev}", fg=TEXT_PRIMARY)
        except queue.Empty:
            pass

        if self.running:
            self.root.after(60, self.poll_ui)


if __name__ == "__main__":
    VisualHintApp().root.mainloop()
