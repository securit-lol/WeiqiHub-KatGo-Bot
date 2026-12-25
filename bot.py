import random
import subprocess
import sys
import time
from itertools import takewhile

import pyautogui

pyautogui.FAILSAFE = False

KATAGO_PATH = r"C:\Users\koval\Desktop\KataGo\katago.exe"
MODEL_PATH = r"C:\Users\koval\Desktop\KataGo\kata1-b28c512nbt-s13255194368-d5935380940.bin.gz"

ENABLE_CALIBRATION = False

TOP_LEFT_X = 78        # X coordinate of A19
TOP_LEFT_Y = 109       # Y coordinate of A19
BOTTOM_RIGHT_X = 881   # X coordinate of T1
BOTTOM_RIGHT_Y = 912   # Y coordinate of T1

MIN_THINK_TIME = 0.5
MAX_THINK_TIME = 2.0

BOARD_SIZE = 19
COLUMNS = "ABCDEFGHJKLMNOPQRST"
STEP_X = (BOTTOM_RIGHT_X - TOP_LEFT_X) / (BOARD_SIZE - 1)
STEP_Y = (BOTTOM_RIGHT_Y - TOP_LEFT_Y) / (BOARD_SIZE - 1)
POINTS = [(c, r) for c in range(BOARD_SIZE) for r in range(BOARD_SIZE)]

BLACK_MAX_BRIGHTNESS = 90
WHITE_MIN_BRIGHTNESS = 165
POLL_INTERVAL = 0.2
CONFIRMATIONS = 2

MAX_RETRIES = 5

LEVELS = {
    "1": {
        "description": "Total novice (~25-30 kyu, almost random moves)",
        "overrides": "maxVisits=1",
        "weak": {"pick_frac": 0.008, "min_k": 2, "notice_prob": 0.00, "blunder_prob": 0.35},
    },
    "2": {
        "description": "Beginner (~20 kyu, very frequent blunders)",
        "overrides": "maxVisits=1",
        "weak": {"pick_frac": 0.020, "min_k": 3, "notice_prob": 0.05, "blunder_prob": 0.15},
    },
    "3": {
        "description": "Weak amateur (~15 kyu, misses most tactics)",
        "overrides": "maxVisits=1",
        "weak": {"pick_frac": 0.050, "min_k": 4, "notice_prob": 0.15, "blunder_prob": 0.05},
    },
    "4": {
        "description": "Casual amateur (~10 kyu, frequent mistakes)",
        "overrides": "maxVisits=1",
        "weak": {"pick_frac": 0.120, "min_k": 5, "notice_prob": 0.30, "blunder_prob": 0.00},
    },
    "5": {
        "description": "Intermediate (~5 kyu, solid shapes with tactical slips)",
        "overrides": "maxVisits=1",
        "weak": {"pick_frac": 0.280, "min_k": 6, "notice_prob": 0.50, "blunder_prob": 0.00},
    },
    "6": {
        "description": "Strong amateur (~1-2 dan, raw neural net with slight noise)",
        "overrides": "maxVisits=1",
        "weak": {"pick_frac": 0.650, "min_k": 10, "notice_prob": 0.80, "blunder_prob": 0.00},
    },
    "7": {
        "description": "High dan (KataGo search, 25 visits)",
        "overrides": "maxVisits=25,chosenMoveTemperature=0.2",
        "weak": None,
    },
    "8": {
        "description": "Maximum thinking level (KataGo search, 1000 visits)",
        "overrides": "maxVisits=1000,chosenMoveTemperature=0.0",
        "weak": None,
    },
}


def to_pixels(col, row):
    return int(TOP_LEFT_X + col * STEP_X), int(TOP_LEFT_Y + row * STEP_Y)


def gtp_to_cell(move):
    return COLUMNS.index(move[0].upper()), BOARD_SIZE - int(move[1:])


def cell_to_gtp(col, row):
    return f"{COLUMNS[col]}{BOARD_SIZE - row}"


def park_mouse():
    pyautogui.moveTo(0, 0)


def calibrate():
    print("\nStar-point calibration")
    time.sleep(3)
    for name in ("D16", "Q16", "Q4", "D4"):
        pyautogui.moveTo(*to_pixels(*gtp_to_cell(name)), duration=0.5)
        if input(f"Is the cursor on point {name}? (y/n): ").strip().lower() != "y":
            sys.exit()
    park_mouse()


def choose_level():
    print("\nDifficulty:")
    for key, level in LEVELS.items():
        print(f"{key} - {level['description']}")
    while True:
        choice = input(f"Selection (1-{len(LEVELS)}): ").strip()
        if choice in LEVELS:
            return LEVELS[choice]
        print(f"Enter a number from 1 to {len(LEVELS)}")


def parse_raw_nn(reply):
    lines = reply.splitlines()
    data = {}
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("="):
            line = line[1:].strip()
        if line == "policy":
            grid = []
            for row in range(BOARD_SIZE):
                i += 1
                for col, val in enumerate(lines[i].strip().split()):
                    grid.append(((col, row), None if val == "NAN" else float(val)))
            data["policy"] = grid
        elif line == "whiteOwnership":
            ownership = {}
            for row in range(BOARD_SIZE):
                i += 1
                for col, val in enumerate(lines[i].strip().split()):
                    ownership[(col, row)] = float(val)
            data["whiteOwnership"] = ownership
        elif " " in line:
            key, val = line.split(" ", 1)
            try:
                data[key] = float(val)
            except ValueError:
                data[key] = val
        i += 1
    return data


class Engine:
    def __init__(self, overrides, weak_config=None):
        self.weak_config = weak_config
        extra = "allowResignation=false,rootPruneUselessMoves=false"
        full_overrides = f"{overrides},{extra}" if overrides else extra
        self.process = subprocess.Popen(
            [KATAGO_PATH, "gtp", "-model", MODEL_PATH, "-override-config", full_overrides],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
        )
        self.send("name")

    def send(self, command):
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()
        return "".join(takewhile(lambda line: line != "\n", self.process.stdout)).strip()

    def _genmove_gtp(self, color, started):
        reply = self.send(f"genmove {color}")
        parts = reply.split(" ")
        if len(parts) < 2:
            sys.exit(f"\n[ERROR] KataGo returned an invalid response: '{reply}'\n"
                     "The engine either crashed or is not ready. Exiting.")
        return parts[1], time.time() - started

    def _pick_weak_pos(self, candidates, best_pos, best_p):
        cfg = self.weak_config
        if best_pos is not None and best_p >= 0.85 and random.random() < cfg["notice_prob"]:
            return best_pos
        if random.random() < cfg["blunder_prob"]:
            return random.choice(candidates)[0]
        k = min(len(candidates), max(cfg["min_k"], int(round(len(candidates) * cfg["pick_frac"]))))
        sample = random.sample(candidates, k)
        return max(sample, key=lambda item: item[1])[0]

    def _genmove_weak(self, color, started):
        sym = random.randint(0, 7)
        reply = self.send(f"kata-raw-nn {color} {sym}")
        if not reply.startswith("="):
            sys.exit(f"\n[ERROR] KataGo returned an invalid response: '{reply}'\n"
                     "The engine either crashed or is not ready. Exiting.")

        raw = parse_raw_nn(reply)
        legal = [(pos, prob) for pos, prob in raw.get("policy", []) if prob is not None]
        ownership = raw.get("whiteOwnership", {})
        policy_pass = raw.get("policyPass", 0.0)

        if not legal:
            self.send(f"play {color} pass")
            return "pass", time.time() - started

        best_pos, best_p = max(legal, key=lambda item: item[1])

        unsettled = [pos for pos, _ in legal if abs(ownership.get(pos, 0.0)) < 0.95]
        if policy_pass >= 0.95 and not unsettled:
            self.send(f"play {color} pass")
            return "pass", time.time() - started

        active = [
            (pos, prob) for pos, prob in legal
            if not (abs(ownership.get(pos, 0.0)) > 0.90 and prob < 0.002)
        ]

        remaining = active if len(active) >= 5 else legal
        for _ in range(10):
            if not remaining:
                break
            pos = self._pick_weak_pos(remaining, best_pos, best_p)
            move = cell_to_gtp(*pos)
            play_reply = self.send(f"play {color} {move}")
            if play_reply.startswith("="):
                return move, time.time() - started
            remaining = [(p_pos, p_val) for p_pos, p_val in remaining if p_pos != pos]
            if pos == best_pos:
                best_pos, best_p = max(remaining, key=lambda item: item[1]) if remaining else (None, 0.0)

        return self._genmove_gtp(color, started)

    def genmove(self, color):
        started = time.time()
        if self.weak_config is not None:
            return self._genmove_weak(color, started)
        return self._genmove_gtp(color, started)

    def new_game(self):
        self.send("clear_board")
        self.send(f"boardsize {BOARD_SIZE}")
        self.send("time_settings 300 30 3")


def empty_board():
    return {pos: "empty" for pos in POINTS}


def classify(brightness):
    if brightness < BLACK_MAX_BRIGHTNESS:
        return "b"
    if brightness > WHITE_MIN_BRIGHTNESS:
        return "w"
    return "empty"


def scan_board():
    img = pyautogui.screenshot()
    offset = int(STEP_X * 0.25)
    state = {}
    for pos in POINTS:
        x, y = to_pixels(*pos)
        corners = [(x + dx, y + dy) for dx in (-offset, offset) for dy in (-offset, offset)]
        state[pos] = classify(sum(sum(img.getpixel(p)) for p in corners) / 12)
    return state


def update_board_from_scan(board, scanned):
    missed = {}
    for pos, value in scanned.items():
        if board[pos] != "empty" and value == "empty":
            board[pos] = "empty"
        elif board[pos] == "empty" and value != "empty":
            missed[pos] = value
    return missed


def sync_stones(engine, board, stones):
    for pos, color in stones.items():
        board[pos] = color
        engine.send(f"play {color} {cell_to_gtp(*pos)}")
        print(f"Synced stone: {color} {cell_to_gtp(*pos)}")


def sync_existing_stones(engine, board):
    scanned = scan_board()
    stones = {pos: v for pos, v in scanned.items() if v != "empty"}
    sync_stones(engine, board, dict(sorted(stones.items(), key=lambda s: s[1])))
    values = list(stones.values())
    return "b" if values.count("b") <= values.count("w") else "w"


def wait_for_opponent(color, board):
    print(f"Waiting for the opponent's move ({color})... Ctrl+C resets the game")
    candidate, matches = None, 0
    prev_scan = dict(board)

    while True:
        time.sleep(POLL_INTERVAL)
        scanned = scan_board()
        update_board_from_scan(board, scanned)

        new_this_tick = [
            pos for pos, value in scanned.items()
            if value == color and board[pos] != color and prev_scan[pos] != color
        ]
        if len(new_this_tick) == 1:
            candidate, matches = new_this_tick[0], 1
        elif candidate and scanned[candidate] == color:
            matches += 1
        elif candidate:
            candidate, matches = None, 0
        prev_scan = scanned

        if candidate and matches >= CONFIRMATIONS:
            board.update({pos: value for pos, value in scanned.items() if value != "empty"})
            return cell_to_gtp(*candidate)


def request_free_move(engine, color, board):
    total_think = 0.0
    for _ in range(MAX_RETRIES):
        move, think_time = engine.genmove(color)
        total_think += think_time
        if move.lower() in ("resign", "pass"):
            return move, total_think

        cell = gtp_to_cell(move)
        scanned = scan_board()
        missed = update_board_from_scan(board, scanned)
        if scanned[cell] == "empty":
            return move, total_think

        print(f"Bot wanted {move}, but that point is occupied. Syncing the missed stone(s) and asking for another move")
        reply = engine.send("undo")
        if not reply.startswith("="):
            print(f"[WARNING] undo failed: '{reply}'")
        missed.setdefault(cell, scanned[cell])
        sync_stones(engine, board, missed)
    return None, total_think


def bot_move(engine, color, board):
    move, think_time = request_free_move(engine, color, board)

    if move is None:
        print("[ERROR] The bot could not find a free point to play. Stopping this game")
        return False
    if move.lower() == "resign":
        print("The bot resigned")
        return False
    if move.lower() == "pass":
        print("The bot passes, click pass in the client yourself")
        return True

    message = f"KataGo thought for {think_time:.1f} s"
    pause = random.uniform(MIN_THINK_TIME, MAX_THINK_TIME) - think_time
    if pause > 0:
        print(f"{message}, waiting another {pause:.1f} s")
        time.sleep(pause)
    else:
        print(message)

    print(f"Bot move: {move}")
    cell = gtp_to_cell(move)
    board[cell] = color
    pyautogui.click(*to_pixels(*cell))
    park_mouse()
    return True


def play_game(engine, color):
    opponent = "w" if color == "b" else "b"
    engine.new_game()

    print("\nGame started, switch to the WeiqiHub window. Ctrl+C resets the game")
    time.sleep(2)
    park_mouse()
    time.sleep(1)

    board = empty_board()
    bot_to_move = sync_existing_stones(engine, board) == color

    while True:
        if bot_to_move:
            if not bot_move(engine, color, board):
                return
        else:
            move = wait_for_opponent(opponent, board)
            print(f"Opponent move: {move}")
            engine.send(f"play {opponent} {move}")
        bot_to_move = not bot_to_move


def main():
    if ENABLE_CALIBRATION:
        calibrate()

    level = choose_level()
    print(f"\nLoading KataGo ({level['description']})...")
    engine = Engine(level["overrides"], level["weak"])
    print("Engine ready")

    while True:
        try:
            color = input("\nWhich color should the bot play? (b, w, or q to exit): ").strip().lower()
            if color == "q":
                engine.send("quit")
                return
            if color not in ("b", "w"):
                print("Enter b or w")
                continue
            play_game(engine, color)
        except KeyboardInterrupt:
            print("\nGame interrupted, board reset")
            park_mouse()
            time.sleep(1)


if __name__ == "__main__":
    main()
