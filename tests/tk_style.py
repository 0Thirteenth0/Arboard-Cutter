"""Theme renderer used only by the frozen Tk comparison window."""

import os
import sys
from pathlib import Path
from tkinter import font

from PIL import Image, ImageDraw, ImageFont, ImageTk


def work_areas(window):
    """Return usable rectangles in desktop coordinates, primary first."""
    if sys.platform == "win32":
        try:
            import win32api
        except ImportError:
            pass
        else:
            try:
                monitors = [win32api.GetMonitorInfo(handle) for handle, _, _ in win32api.EnumDisplayMonitors()]
                if monitors:
                    return [m["Work"] for m in sorted(monitors, key=lambda m: m["Flags"], reverse=True)]
            except win32api.error:
                pass
    return [(0, 0, window.winfo_screenwidth(), window.winfo_screenheight())]


def _photo(root, key, image):
    """Reuse Tcl image names so a theme change also recolors existing controls."""
    photos = root._studio_photos
    if key in photos:
        photos[key].paste(image)
    else:
        photos[key] = ImageTk.PhotoImage(image, master=root)
    return photos[key]


def command_icons(root, colors):
    # Render the local Windows glyphs at the monitor scale. All commands
    # retain their text labels if the optional symbol face isn't available.
    directory = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    size = round(16 * root._ui_scale)
    for filename in ("SegoeIcons.ttf", "segmdl2.ttf"):
        try:
            face = ImageFont.truetype(str(directory / filename), size)
            break
        except OSError:
            continue
    else:
        return {}
    glyphs = {
        "add_files": "\ue710", "load": "\ue8e5", "save": "\ue74e", "fit": "\ue9a6",
        "export": "\ue898", "browse_folder": "\ue8b7", "queue": "\ue8fd", "log": "\ue9d9",
        "panels": "\ue8a9", "settings": "\ue9e9", "presets": "\ue734", "cancel": "\ue711",
    }
    icons = {}
    for key, glyph in glyphs.items():
        ink = "text_primary"
        if key in ("panels", "settings", "presets", "add_files"):
            ink = "accent"
        elif key == "export":
            ink = "primary_button_fg"
        elif key == "cancel":
            ink = "danger"
        image = Image.new("RGBA", (size + 6, size + 2))
        draw = ImageDraw.Draw(image)
        x, y, r, b = face.getbbox(glyph)
        draw.text(((size - r - x) / 2 + 1, (size - b - y) / 2 + 1), glyph, fill=colors[ink], font=face)
        icons[key] = _photo(root, key, image)
    return icons


def _control_images(root, style, c):
    """Use small stretchable borders, leaving input and keyboard handling to ttk."""
    edge = round(5 * root._ui_scale)
    size = 2 * edge + 1
    elements = set(style.element_names())

    def element(name, states, *, circle=False):
        images = []
        for state, fill, line in states:
            # Oversampling just the corners keeps borders clean at 125% DPI.
            # Tk tiles the center via GDI. A tiny repeating patch can turn
            # one field into thousands of native draw calls.
            w, h = (size, size) if circle else (144, 48)
            base = c["app_bg" if name == "Studio.tab" else "card_bg"]
            img = Image.new("RGB", (w * 4, h * 4), base)
            draw = ImageDraw.Draw(img)
            bounds = (0, 0, w * 4 - 1, h * 4 - 1)
            if circle:
                draw.ellipse(bounds, fill=c[fill], outline=c[line], width=4)
                if "selected" in state:
                    draw.ellipse((size, size, size * 3, size * 3), fill=c["primary_button_fg"])
                img = img.resize((round(14 * root._ui_scale),) * 2, Image.Resampling.LANCZOS)
            else:
                draw.rounded_rectangle(bounds, radius=(edge - 1) * 4, fill=c[fill], outline=c[line],
                                       width=8 if state == "focus" else 4)
                img = img.resize((w, h), Image.Resampling.LANCZOS)
            photo = _photo(root, (name, state), img)
            images.append((state, photo) if state else photo)
        if name not in elements:
            options = {"sticky": ""} if circle else {"border": edge, "width": 1, "height": 1, "sticky": "nsew"}
            style.element_create(name, "image", *images, **options)

    disabled = ("disabled", "card_bg_raised", "card_border")
    focus = ("focus", "input_bg", "accent")
    element("Studio.field", [
        ("", "input_bg", "input_border"), disabled, focus, ("active", "input_bg", "border_strong"),
    ])
    element("Studio.indicator", [
        ("", "input_bg", "border_strong"), ("disabled selected", "text_secondary", "text_secondary"),
        disabled, ("selected", "accent", "accent"), ("active", "input_bg", "accent"),
    ], circle=True)
    switches = []
    for state in ("", "disabled selected", "disabled", "active selected", "selected", "active"):
        checked = "selected" in state
        active = "active" in state
        track = ("accent_hover" if active else "accent") if checked else ("border_strong" if active else "input_border")
        knob = "primary_button_fg" if checked else "text_primary"
        if "disabled" in state:
            track, knob = "card_border", "text_secondary"
        img = Image.new("RGB", (120, 64), c["card_bg"])
        draw = ImageDraw.Draw(img)
        draw.rounded_rectangle((0, 0, 119, 63), radius=32, fill=c[track])
        x = 64 if checked else 8
        draw.ellipse((x, 8, x + 47, 55), fill=c[knob])
        img = img.resize((round(30 * root._ui_scale), round(16 * root._ui_scale)), Image.Resampling.LANCZOS)
        photo = _photo(root, ("Studio.switch", state), img)
        switches.append((state, photo) if state else photo)
    if "Studio.switch" not in elements:
        style.element_create("Studio.switch", "image", *switches, sticky="")
    style.layout("Switch.TCheckbutton", [
        ("Checkbutton.focus", {"side": "left", "children": [
            ("Studio.switch", {"sticky": ""}),
        ]}),
    ])
    element("Studio.button", [
        ("", "button_bg", "button_border"), disabled, ("pressed", "selection_bg", "accent"),
        ("selected", "selection_bg", "accent"), focus, ("active", "button_hover", "border_strong"),
    ])
    element("Studio.primary", [
        ("", "accent", "accent"), disabled, ("pressed", "accent_hover", "primary_button_fg"),
        ("focus", "accent", "text_primary"), ("active", "accent_hover", "accent_hover"),
    ])
    element("Studio.tab", [
        ("", "app_bg", "app_bg"), ("focus", "button_bg", "accent"),
        ("selected", "card_bg", "card_border"), ("active", "button_bg", "button_bg"),
    ])
    for name, skin in (("TButton", "button"), ("Accent.TButton", "primary"), ("Tab.TButton", "tab")):
        style.layout(name, [("Studio." + skin, {"sticky": "nswe", "children": [
            ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]}),
        ]})])
    for name in ("Entry", "Combobox", "Spinbox"):
        children = []
        if name == "Combobox":
            children.append(("Combobox.downarrow", {"side": "right", "sticky": "ns"}))
        elif name == "Spinbox":
            children.append(("null", {"side": "right", "children": [
                ("Spinbox.uparrow", {"side": "top"}), ("Spinbox.downarrow", {"side": "bottom"}),
            ]}))
        children.append((name + ".padding", {"sticky": "nswe", "children": [(name + ".textarea", {"sticky": "nswe"})]}))
        style.layout("T" + name, [("Studio.field", {"sticky": "nswe", "children": children})])
    style.layout("TRadiobutton", [
        ("Studio.indicator", {"side": "left", "sticky": ""}),
        ("Radiobutton.padding", {"side": "left", "children": [
            ("Radiobutton.focus", {"children": [("Radiobutton.label", {"sticky": "nswe"})]}),
        ]}),
    ])


def style_studio(root, style, c):
    if not hasattr(root, "_studio_photos"):
        root._studio_photos = {}
        families = set(font.families(root))
        root._ui_face = "Segoe UI Variable Text" if "Segoe UI Variable Text" in families else "Segoe UI"
        root._ui_bold = "Segoe UI Variable Text Semibold" if "Segoe UI Variable Text Semibold" in families else "Segoe UI Semibold"
    root._icons = command_icons(root, c)
    face, bold = root._ui_face, root._ui_bold
    scale = root._ui_scale
    _control_images(root, style, c)
    style.configure(".", font=(face, 9), background=c["card_bg"], foreground=c["text_primary"],
                    bordercolor=c["card_border"], lightcolor=c["card_bg"], darkcolor=c["card_bg"])
    style.configure("TFrame", background=c["app_bg"])
    for name in ("CardBody.TFrame", "Card.TFrame"):
        style.configure(name, background=c["card_bg"])
    style.configure("Card.TFrame", borderwidth=1, relief="solid", bordercolor=c["card_border"])
    style.configure("TLabel", background=c["card_bg"], foreground=c["text_primary"])
    style.configure("Title.TLabel", background=c["app_bg"], font=(bold, 13))
    style.configure("Root.TLabel", background=c["app_bg"])
    style.configure("RootMuted.TLabel", background=c["app_bg"], foreground=c["text_secondary"])
    style.configure("Section.TLabel", font=(bold, 11))
    style.configure("Muted.TLabel", foreground=c["text_secondary"])
    style.configure("Empty.TLabel", background=c["table_row_bg"], foreground=c["text_secondary"])
    style.configure("TSeparator", background=c["card_border"], lightcolor=c["card_border"], darkcolor=c["card_border"])

    style.configure("TButton", width=0, padding=(7, 3), background=c["card_bg"], font=(bold, 9))
    style.configure("Compact.TButton", padding=(4, 1), font=(face, 9))
    style.configure("Tab.TButton", background=c["app_bg"], padding=(7, 2))
    style.configure("Danger.TButton", foreground=c["danger"], padding=(10, 7))
    style.configure("Accent.TButton", foreground=c["primary_button_fg"], padding=(10, 7))
    for name in ("TButton", "Accent.TButton", "Danger.TButton"):
        style.map(name, foreground=[("disabled", c["text_secondary"])])
    style.map("Tab.TButton", foreground=[("selected", c["text_primary"]), ("!selected", c["text_secondary"])])
    for name in ("TRadiobutton", "Switch.TCheckbutton"):
        style.configure(name, padding=(5, 3, 1, 3), background=c["card_bg"], focuscolor=c["accent"])
        style.map(name, foreground=[("disabled", c["text_secondary"])],
                  background=[("active", c["card_bg"]), ("selected", c["card_bg"])])
    for name in ("TEntry", "TCombobox", "PanelCount.TSpinbox"):
        style.configure(name, padding=(6, 3), fieldbackground=c["input_bg"], background=c["input_bg"],
                        insertcolor=c["text_primary"], foreground=c["text_primary"], arrowcolor=c["text_secondary"],
                        bordercolor=c["input_bg"], lightcolor=c["input_bg"], darkcolor=c["input_bg"],
                        selectbackground=c["selection_bg"], selectforeground=c["selection_fg"])
        style.map(name, background=[("disabled", c["card_bg_raised"]), ("!disabled", c["input_bg"])],
                  fieldbackground=[("disabled", c["card_bg_raised"]), ("!disabled", c["input_bg"])],
                  foreground=[("disabled", c["text_secondary"]), ("!disabled", c["text_primary"])],
                  arrowcolor=[("disabled", c["text_secondary"]), ("active", c["accent"]), ("!active", c["text_primary"])])
    root.option_add("*TCombobox*Listbox.background", c["input_bg"])
    root.option_add("*TCombobox*Listbox.foreground", c["text_primary"])
    root.option_add("*TCombobox*Listbox.selectBackground", c["selection_bg"])
    root.option_add("*TCombobox*Listbox.selectForeground", c["selection_fg"])

    style.configure("Export.Horizontal.TProgressbar", thickness=3, borderwidth=0, bordercolor=c["card_bg_raised"],
                    background=c["accent"], troughcolor=c["card_bg_raised"], lightcolor=c["accent"], darkcolor=c["accent"])
    style.configure("Vertical.TScrollbar", background=c["scrollbar"], troughcolor=c["card_bg_raised"],
                    bordercolor=c["card_bg_raised"], lightcolor=c["scrollbar"], darkcolor=c["scrollbar"],
                    arrowcolor=c["text_secondary"], arrowsize=12, gripcount=0)
    style.map("Vertical.TScrollbar", background=[("pressed", c["accent"]), ("active", c["text_secondary"])])
    style.configure("Treeview", background=c["table_row_bg"], fieldbackground=c["table_row_bg"],
                    foreground=c["text_primary"], bordercolor=c["card_border"], rowheight=round(27 * scale))
    style.map("Treeview", background=[("selected", c["table_selected_bg"])], foreground=[("selected", c["table_selected_fg"])])
    style.configure("Treeview.Heading", background=c["table_header_bg"], foreground=c["text_secondary"],
                    bordercolor=c["table_header_bg"], lightcolor=c["table_header_bg"], darkcolor=c["table_header_bg"],
                    font=(bold, 9), padding=(3, 4), relief="flat")
    style.map("Treeview.Heading", background=[("active", c["table_header_bg"])], relief=[("pressed", "flat")])
