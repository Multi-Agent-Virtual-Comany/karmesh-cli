"""Shared terminal presentation. Never parse model output as Rich markup."""

from importlib.metadata import version

from rich.console import Console
from rich.text import Text

console = Console(highlight=False)
# Each glyph occupies eight cells. Keep the gaps independent of color support.
GLYPHS = (
    ("██    ██", "██  ▄██▀", "█████▀  ", "██  ▀██▄", "██    ██"),
    (" ▄████▄ ", "██▀  ▀██", "████████", "██    ██", "██    ██"),
    ("██████▄ ", "██   ▐██", "██████▀ ", "██  ▀██▄", "██    ██"),
    ("██▄  ▄██", "███▄▄███", "██ ▀▀ ██", "██    ██", "██    ██"),
    ("████████", "██      ", "██████  ", "██      ", "████████"),
    (" ▄██████", "██▄     ", " ▀████▄ ", "     ▀██", "██████▀ "),
    ("██    ██", "██    ██", "████████", "██    ██", "██    ██"),
)
COLORS = ("#46e6bd", "#40dccf", "#42cbed", "#62afff", "#8398ff", "#ab8afa", "#ca89fa")
COMMANDS = {
    "/model": "Model and rates",
    "/wallet": "Check balance",
    "/clear": "Forget conversation",
    "/help": "Show shortcuts",
    "/exit": "End session",
}


def unicode_ok():
    try:
        "█▄▀▐─◆›".encode(console.encoding)
    except UnicodeEncodeError:
        return False
    return True


def logo():
    width = min(console.width, 72)
    if width < 64 or not unicode_ok():
        return Text(
            "  >> K A R M E S H" if width >= 20 else "KARMESH", style="bold cyan"
        )
    art = Text()
    for i, row in enumerate(zip(*GLYPHS, strict=True)):
        if i:
            art.append("\n")
        art.append(" " * ((width - 62) // 2))
        for letter, color in zip(row, COLORS, strict=True):
            art.append(letter, color)
            art.append(" ")
    return art


def help_menu(live):
    for name, description in COMMANDS.items():
        if live or name != "/clear":
            console.print(Text.assemble((f"  {name:<10}", "bold cyan"), description))


def welcome(*, model, wallet, rates, email=None):
    live = email is not None
    console.print()
    console.print(logo())
    console.print()
    heading = Text.assemble(
        ("  Karmesh ", "bold"),
        (f"v{version('karmesh-cli')}  ", "dim"),
        (
            " PAID CHAT " if live else " OFFLINE DEMO ",
            "bold black on bright_magenta" if live else "bold black on bright_cyan",
        ),
    )
    console.print(heading)
    rule = Text(
        ("─" if unicode_ok() else "-") * min(console.width, 72), style="dim cyan"
    )
    console.print(rule)
    if live:
        console.print(Text.assemble(("  Account   ", "dim"), email))
    console.print(Text.assemble(("  Model     ", "dim"), (model, "bold cyan")))
    console.print(Text.assemble(("  Wallet    ", "dim"), (wallet, "bold green")))
    console.print(Text.assemble(("  Per 1M    ", "dim"), rates))
    console.print(rule)
    console.print(
        "  Earlier turns are sent and billed again."
        if live
        else "  No network or real charges. Balance resets on exit.",
        style="dim",
    )
    if not live:
        console.print(
            "  Start [bold cyan]karmesh[/] for guided sign-in and live tasks."
        )
    console.print(
        "  " + "   ".join(k for k in COMMANDS if live or k != "/clear"),
        style="bold cyan",
    )


def read_prompt():
    console.print()
    try:
        return console.input(
            "[bold cyan]  You " + ("›" if unicode_ok() else ">") + " [/]"
        ).strip()
    except (KeyboardInterrupt, EOFError):
        console.print()
        return "/exit"


def assistant():
    console.print(
        "  " + ("◆" if unicode_ok() else "*") + " Karmesh", style="bold magenta"
    )


def receipt(item):
    console.print()
    console.print(
        Text.assemble(
            (f"{item['input']} in / {item['output']} out", "dim"),
            (f"  |  USD {item['usd']}", "cyan"),
            (f"  |  Available USD {item['available']}", "green"),
        )
    )
    console.print(Text("Receipt  " + item["receipt"], style="dim"))
