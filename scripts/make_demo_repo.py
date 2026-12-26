"""Create a reproducible demo repository with explicitly synthetic Git history."""

import argparse
import gzip
import os
import subprocess
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from textwrap import dedent


def build_sources() -> dict[str, str]:
    """Return deterministic source files; no reason codes or external effects."""
    modules = {
        "pricing": """
def calculate_price(amount: float, units: int, member: bool = False) -> float:
    "Return a discounted total; reject negative amounts or quantities."
    if amount < 0 or units < 0:
        raise ValueError("negative input")
    total = amount * units
    if units >= 10:
        total *= 0.9
    if member and total >= 100:
        total -= 5
    if total > 500:
        total *= 0.95
    return round(max(0, total), 2)

def tax_amount(amount: float, rate: float) -> float:
    "Return nonnegative tax rounded to cents."
    taxable = max(0, amount)
    tax = taxable * max(0, rate)
    return round(tax, 2)

def apply_credit(amount: float, credit: float) -> float:
    "Apply credit without producing a negative balance."
    available = max(0, credit)
    remaining = amount - available
    return max(0, remaining)

def unit_price(amount: float, units: int) -> float:
    "Return price per unit; reject nonpositive quantities."
    if units <= 0:
        raise ValueError("units must be positive")
    result = amount / units
    return round(result, 2)

def format_price(amount: float) -> str:
    "Format a nonnegative amount with two decimal places."
    value = max(0, amount)
    rounded = round(value, 2)
    return f"{rounded:.2f}"
""",
        "shipping": """
def shipping_cost(weight: float, distance: int, express: bool = False) -> float:
    "Return shipping cost, including heavy and remote surcharges."
    if weight < 0 or distance < 0:
        raise ValueError("negative input")
    cost = 5.0
    if weight > 5:
        cost += (weight - 5) * 2
    if distance >= 100:
        cost += 3
    if distance > 500 and weight > 10:
        cost += 7
    if express:
        cost *= 1.5
    return round(cost, 2)

def delivery_days(distance: int) -> int:
    "Return at least one delivery day."
    kilometres = max(0, distance)
    days = kilometres // 200 + 1
    return days

def package_volume(length: float, width: float, height: float) -> float:
    "Return volume; reject negative dimensions."
    if min(length, width, height) < 0:
        raise ValueError("negative dimension")
    volume = length * width * height
    return volume

def is_remote(postcode: str) -> bool:
    "Remote postcodes start with 9."
    cleaned = postcode.strip()
    prefix = cleaned[:1]
    return prefix == "9"

def tracking_label(reference: str) -> str:
    "Normalize a tracking reference."
    cleaned = reference.strip()
    normalized = cleaned.upper()
    return "TRACK-" + normalized
""",
        "inventory": """
def reorder_quantity(stock: int, demand: int, lead_days: int) -> int:
    "Return stock needed to cover demand plus a safety margin."
    if min(stock, demand, lead_days) < 0:
        raise ValueError("negative input")
    target = demand * lead_days
    if lead_days > 7:
        target += demand * 2
    if demand >= 20:
        target += 10
    shortage = target - stock
    if shortage <= 0:
        return 0
    if shortage < 5:
        return 5
    return shortage

def stock_after_sale(stock: int, quantity: int) -> int:
    "Reject sales larger than available stock."
    if quantity < 0 or quantity > stock:
        raise ValueError("invalid sale")
    remaining = stock - quantity
    return remaining

def in_stock(stock: int) -> bool:
    "Return whether stock is positive."
    available = max(0, stock)
    present = available > 0
    return present

def pack_count(quantity: int, pack_size: int) -> int:
    "Return the number of whole packs required."
    if quantity < 0 or pack_size <= 0:
        raise ValueError("invalid pack input")
    rounded = quantity + pack_size - 1
    return rounded // pack_size

def normalize_sku(sku: str) -> str:
    "Uppercase and remove spaces from an SKU."
    stripped = sku.strip()
    compact = stripped.replace(" ", "")
    return compact.upper()
""",
        "text": """
def normalize_name(value: str) -> str:
    "Trim and lowercase a name."
    trimmed = value.strip()
    normalized = trimmed.lower()
    return normalized

def initials(value: str) -> str:
    "Return uppercase initials for nonempty words."
    words = value.split()
    letters = [word[0].upper() for word in words]
    return "".join(letters)

def truncate(value: str, limit: int) -> str:
    "Return at most limit characters; reject negative limits."
    if limit < 0:
        raise ValueError("negative limit")
    shortened = value[:limit]
    return shortened

def word_count(value: str) -> int:
    "Count whitespace-separated words."
    stripped = value.strip()
    words = stripped.split()
    return len(words)

def slug(value: str) -> str:
    "Create a lowercase hyphenated slug."
    lowered = value.lower()
    words = lowered.split()
    return "-".join(words)
""",
        "stats": """
def mean(values: list[float]) -> float:
    "Return arithmetic mean; reject empty input."
    if not values:
        raise ValueError("empty values")
    total = sum(values)
    return total / len(values)

def clamp(value: float, low: float, high: float) -> float:
    "Clamp to inclusive bounds; reject reversed bounds."
    if low > high:
        raise ValueError("reversed bounds")
    bounded = max(low, value)
    return min(high, bounded)

def span(values: list[float]) -> float:
    "Return maximum minus minimum; reject empty input."
    if not values:
        raise ValueError("empty values")
    upper = max(values)
    return upper - min(values)

def positive_count(values: list[float]) -> int:
    "Count strictly positive values."
    positive = [value for value in values if value > 0]
    count = len(positive)
    return count

def percentage(part: float, whole: float) -> float:
    "Return percentage; reject a zero denominator."
    if whole == 0:
        raise ValueError("zero denominator")
    ratio = part / whole
    return ratio * 100
""",
        "policies": """
def identity(value: int) -> int:
    return value

def fetch_status(url: str) -> int:
    "Fetch HTTP status; excluded as a network-dependent function."
    from urllib.request import urlopen
    with urlopen(url, timeout=2) as response:
        status = response.status
    return status

def documented_absolute(value: int) -> int:
    "Return the nonnegative absolute value of value."
    result = value
    if value < 0:
        result = value
    return result

def is_adult(age: int) -> bool:
    "Return whether age is at least eighteen."
    valid_age = max(0, age)
    adult = valid_age >= 18
    return adult

class DiscountPolicy:
    "A no-argument class with one supported method."

    def apply(self, amount: float) -> float:
        "Apply a ten percent discount to a nonnegative amount."
        original = max(0, amount)
        discount = original * 0.1
        return round(original - discount, 2)
""",
    }
    sources = {f"demo/{name}.py": dedent(source).lstrip() for name, source in modules.items()}
    sources["demo/__init__.py"] = '"""Constructed TestForge demonstration package."""\n'
    sources["NOTE.txt"] = (
        "Constructed demonstration repository. History is scripted, not real development.\n"
        "Results are illustrative and are not research evidence.\n"
        "History dates are fixed between 1 June and 26 October 2026.\n"
    )
    sources["pyproject.toml"] = '[tool.pytest.ini_options]\npythonpath = ["."]\n'
    sources[".gitignore"] = "__pycache__/\n.pytest_cache/\n.coverage*\n"
    cases = [
        ("text", "normalize_name", "' ALICE '", "'alice'"),
        ("text", "initials", "'Ada Lovelace'", "'AL'"),
        ("text", "truncate", "'hello', 3", "'hel'"),
        ("text", "word_count", "'a b c'", "3"),
        ("text", "slug", "'Hello World'", "'hello-world'"),
        ("stats", "mean", "[2, 4]", "3"),
        ("stats", "clamp", "15, 0, 10", "10"),
        ("stats", "span", "[2, 8, 5]", "6"),
        ("stats", "positive_count", "[-1, 0, 3]", "1"),
        ("stats", "percentage", "1, 4", "25"),
    ]
    tests = "from demo import inventory, pricing, stats, text\n\n"
    for module, name, arguments, expected in cases:
        tests += f"def test_{name}():\n    assert {module}.{name}({arguments}) == {expected}\n\n"
    tests += (
        "def test_weak_tax():\n    assert pricing.tax_amount(100, 0.2) >= 0\n\n"
        "def test_weak_stock():\n    assert isinstance(inventory.in_stock(4), bool)\n"
    )
    sources["tests/test_baseline.py"] = tests
    return sources


def write_sources(destination: Path) -> None:
    """Create a source-only preview, refusing to overwrite any existing folder."""
    destination.mkdir(parents=True, exist_ok=False)
    for name, source in build_sources().items():
        path = destination / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)


def create_demo_repo(destination: Path, archive: Path) -> None:
    """Create 50 synthetic commits and a reproducible tarball; never overwrite."""
    if archive.exists():
        raise FileExistsError(archive)
    write_sources(destination)
    environment = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "TestForge Synthetic Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "TestForge Synthetic Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    }

    def git(*arguments: str) -> None:
        subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *arguments],
            cwd=destination,
            env=environment,
            check=True,
            capture_output=True,
        )

    git("init", "--initial-branch=main", "--template=")
    start = datetime(2026, 6, 1, 12, tzinfo=UTC)
    for revision in range(50):
        timestamp = (start + timedelta(days=revision * 3)).isoformat()
        environment["GIT_AUTHOR_DATE"] = timestamp
        environment["GIT_COMMITTER_DATE"] = timestamp
        if revision:
            module = ("pricing", "shipping", "inventory")[(revision - 1) % 3]
            path = destination / "demo" / f"{module}.py"
            lines = path.read_text().splitlines()
            lines = [line for line in lines if "# scripted revision:" not in line]
            lines.insert(2, f"    # scripted revision: {revision}")
            path.write_text("\n".join(lines) + "\n")
        git("add", ".")
        git("commit", "--no-gpg-sign", "-m", f"Synthetic fixture revision {revision:02d}")
    archive.parent.mkdir(parents=True, exist_ok=True)
    with archive.open("wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as output:
                for path in sorted(destination.rglob("*")):
                    relative = path.relative_to(destination)
                    # Index embeds filesystem timestamps; rebuild it with git reset
                    # --mixed HEAD after extracting. Reflogs are not history objects.
                    if relative == Path(".git/index") or ".git/logs" in relative.as_posix():
                        continue
                    if "__pycache__" in relative.parts or ".pytest_cache" in relative.parts:
                        continue
                    info = output.gettarinfo(str(path), arcname=f"demo_repo/{relative}")
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0
                    info.mode = 0o755 if path.is_dir() else 0o644
                    if path.is_file():
                        with path.open("rb") as handle:
                            output.addfile(info, handle)
                    else:
                        output.addfile(info)


def main() -> None:
    """Generate only the separate demo fixture, never TestForge project commits."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--sources-only", action="store_true")
    args = parser.parse_args()
    if args.sources_only:
        write_sources(args.destination)
    else:
        archive = args.archive or args.destination.with_suffix(".tar.gz")
        create_demo_repo(args.destination, archive)


if __name__ == "__main__":
    main()
