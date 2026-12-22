import os
import time

# --- Setup PyAutoGUI with Safety ---
try:
    import pyautogui
    pyautogui.FAILSAFE = True
    # Just enough for the app to keep up. This was half a second after every single action.
    pyautogui.PAUSE = 0.05
except ImportError:
    pass # Handled gracefully in functions if missing

def get_screen_info() -> str:
    """Returns the screen resolution and current mouse coordinates."""
    try:
        width, height = pyautogui.size()
        x, y = pyautogui.position()
        return f"Screen Resolution: {width}x{height}. Current Mouse Position: (X: {x}, Y: {y})"
    except Exception as e:
        return f"Error getting screen info: {e}"

def mouse_move_and_click(x: int, y: int, button: str = "left", double_click: bool = False) -> str:
    """Moves the mouse to specific coordinates and clicks. button can be 'left' or 'right'."""
    try:
        x, y = int(x), int(y)
        pyautogui.moveTo(x, y, duration=0.12, tween=pyautogui.easeInOutQuad)
        if double_click:
            pyautogui.doubleClick(button=button)
            return f"Double-clicked {button} button at ({x}, {y})."
        else:
            pyautogui.click(button=button)
            return f"Clicked {button} button at ({x}, {y})."
    except pyautogui.FailSafeException:
        return "ERROR: Action aborted! User triggered PyAutoGUI corner failsafe."
    except Exception as e:
        return f"Error clicking mouse: {e}"

def keyboard_type(text: str, press_enter: bool = False) -> str:
    """Types a string of text. Optional: press Enter afterwards."""
    try:
        pyautogui.failSafeCheck()
        from tools import ui_tools
        ui_tools.send_text(str(text))
        if press_enter:
            pyautogui.press('enter')
            return f"Typed text and pressed Enter."
        return f"Typed text successfully."
    except pyautogui.FailSafeException:
        return "ERROR: Action aborted! User triggered PyAutoGUI corner failsafe."
    except Exception as e:
        return f"Error typing: {e}"

def keyboard_press(key: str) -> str:
    """Presses a specific keyboard key (e.g., 'enter', 'win', 'tab', 'up', 'down')."""
    try:
        pyautogui.press(key)
        return f"Pressed key '{key}'."
    except pyautogui.FailSafeException:
        return "ERROR: Action aborted! User triggered PyAutoGUI corner failsafe."
    except Exception as e:
        return f"Error pressing key: {e}"

def keyboard_hotkey(key1: str, key2: str = "", key3: str = "") -> str:
    """Presses a combination of keys (e.g., key1='ctrl', key2='c')."""
    try:
        keys = [k for k in [key1, key2, key3] if k]
        pyautogui.hotkey(*keys)
        return f"Pressed hotkey: {' + '.join(keys)}."
    except pyautogui.FailSafeException:
        return "ERROR: Action aborted! User triggered PyAutoGUI corner failsafe."
    except Exception as e:
        return f"Error pressing hotkey: {e}"

def analyze_screen(query: str) -> str:
    """
    Takes a live screenshot using pure Win32 GDI BitBlt (<15ms) and uses Gemini 2.5 Flash
    multimodal vision to inspect the screen with active foreground window context.
    """
    try:
        import screen_copilot
        res = screen_copilot.analyze_screen(query)
        if res.get("success"):
            return res.get("analysis", "No visual output generated.")
        return f"Screen vision failed: {res.get('analysis')}"
    except Exception as e:
        return f"Error analyzing screen: {e}"

def read_screen_text(query: str = "") -> str:
    """Uses Tesseract OCR to read raw text from the screen."""
    try:
        from PIL import ImageGrab
        import pytesseract
        
        screenshot = ImageGrab.grab()
        text = pytesseract.image_to_string(screenshot)
        if not text.strip():
            return "No text detected on the screen."
        return f"Raw Screen Text:\n{text.strip()}"
    except Exception as e:
        if "tesseract is not installed" in str(e).lower() or isinstance(e, FileNotFoundError):
            return "Error: Tesseract OCR is not installed or not in PATH. Please install Tesseract (https://github.com/UB-Mannheim/tesseract/wiki)."
        return f"Error reading screen text: {e}"
