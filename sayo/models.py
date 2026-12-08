"""The models Sayo can use, where they live on disk, and downloading / deleting them.

Sayo keeps its models in its own folder (~/Library/Application Support/Phono Type/models), so
switching models can delete the old one without touching models other apps keep in the
shared Hugging Face cache. Once a model is on disk it loads with no network access.
"""
import re
import shutil
import threading
import time
from pathlib import Path

from . import config

MODELS_DIR = config.APP_DIR / "models"
BLOB_NAME = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")   # Hugging Face names blobs by hash
SHARED_CACHE = Path.home() / ".cache" / "huggingface" / "hub"

# kind: "speech" (audio -> text) or "cleanup" (text -> polished text, and Command Mode).
# provider: how it runs. whisper / parakeet / mlx are downloaded and run on this Mac;
# apple is built into macOS; claude / openai are cloud APIs (only the transcript is sent).
# size_gb: download size. ram_gb: rough memory while loaded.
LOCAL_PROVIDERS = ("whisper", "parakeet", "mlx")
CLOUD_PROVIDERS = ("claude", "openai")
CATALOG = [
    {"id": "mlx-community/whisper-large-v3-turbo", "kind": "speech", "provider": "whisper", "name": "Whisper large-v3 turbo",
     "note": "Recommended. Fast and accurate in 99 languages.", "size_gb": 1.6, "ram_gb": 2},
    {"id": "mlx-community/whisper-small.en-mlx", "kind": "speech", "provider": "whisper", "name": "Whisper small (English)",
     "note": "Smallest and fastest. English only, less accurate.", "size_gb": 0.5, "ram_gb": 1},
    {"id": "mlx-community/whisper-large-v3-mlx", "kind": "speech", "provider": "whisper", "name": "Whisper large-v3",
     "note": "Slower; slightly more accurate on hard audio.", "size_gb": 3.1, "ram_gb": 4},
    {"id": "mlx-community/parakeet-tdt-0.6b-v3", "kind": "speech", "provider": "parakeet",
     "name": "Parakeet v3", "note": "NVIDIA's model. Very fast; 25 European languages. Ignores the dictionary.",
     "size_gb": 2.5, "ram_gb": 2},
    {"id": "apple:speech", "kind": "speech", "provider": "apple", "name": "Apple on-device",
     "note": "Built into macOS. Nothing to download; runs outside the app's memory.", "size_gb": 0, "ram_gb": 0},

    {"id": "mlx-community/Qwen3-4B-Instruct-2507-4bit", "kind": "cleanup", "provider": "mlx", "name": "Qwen3 4B",
     "note": "Light. Older than Qwen3.5 4B; a little more likely to answer instead of edit.", "size_gb": 2.3, "ram_gb": 3},
    {"id": "mlx-community/Qwen3.5-4B-MLX-4bit", "kind": "cleanup", "provider": "mlx", "name": "Qwen3.5 4B",
     "note": "Recommended. Small, fast and the best of the light models in our tests.", "size_gb": 3.1, "ram_gb": 4},
    {"id": "mlx-community/gemma-4-e4b-it-4bit", "kind": "cleanup", "provider": "mlx", "name": "Gemma 4 E4B",
     "note": "Google's small model; good recall on fixes.", "size_gb": 5.2, "ram_gb": 6},
    {"id": "mlx-community/Qwen3-8B-4bit", "kind": "cleanup", "provider": "mlx", "name": "Qwen3 8B",
     "note": "Middle ground for 16 GB Macs.", "size_gb": 4.6, "ram_gb": 6},
    {"id": "mlx-community/Qwen3-30B-A3B-Instruct-2507-4bit", "kind": "cleanup", "provider": "mlx", "name": "Qwen3 30B",
     "note": "Best quality, heavy: holds about 18 GB of memory. Needs 32 GB or more.", "size_gb": 17.2, "ram_gb": 18},
    {"id": "apple:intelligence", "kind": "cleanup", "provider": "apple", "name": "Apple Intelligence",
     "note": "Apple's on-device model. Free and private; nothing to download.", "size_gb": 0, "ram_gb": 0},
    {"id": "claude:claude-haiku-5-5", "kind": "cleanup", "provider": "claude", "name": "Claude Haiku 5.5",
     "note": "Cloud. Fastest and cheapest Claude.", "size_gb": 0, "ram_gb": 0},
    {"id": "claude:claude-sonnet-5-5", "kind": "cleanup", "provider": "claude", "name": "Claude Sonnet 5.5",
     "note": "Cloud. Smarter, a little slower.", "size_gb": 0, "ram_gb": 0},
    {"id": "claude:claude-opus-5-5", "kind": "cleanup", "provider": "claude", "name": "Claude Opus 5.5",
     "note": "Cloud. Most capable; best for Command Mode, slowest.", "size_gb": 0, "ram_gb": 0},
    {"id": "openai", "kind": "cleanup", "provider": "openai", "name": "OpenAI",
     "note": "Cloud. Uses the OpenAI model named below.", "size_gb": 0, "ram_gb": 0},
]
BY_ID = {m["id"]: m for m in CATALOG}


def provider(model_id: str) -> str:
    return BY_ID.get(model_id, {}).get("provider", "mlx")


def downloadable(model_id: str) -> bool:
    return provider(model_id) in LOCAL_PROVIDERS


def _repo_dir(repo: str, root: Path | None = None) -> Path:
    return (root or MODELS_DIR) / ("models--" + repo.replace("/", "--"))


def local_path(repo: str) -> str | None:
    """Folder of a fully downloaded model, or None. Never touches the network.
    Built-in and cloud engines need no files, so they return their id."""
    if not downloadable(repo):
        return repo
    ref = _repo_dir(repo) / "refs" / "main"
    if not ref.exists():
        return None
    snap = _repo_dir(repo) / "snapshots" / ref.read_text().strip()
    return str(snap) if _complete(snap) else None


def _complete(snap: Path) -> bool:
    """Has everything needed to run: config, weights, every file readable and, for a model
    split into shards, every shard its index lists. (Extras like README.md don't matter.
    Hugging Face's own offline lookup accepts half-finished downloads, so check here.)"""
    if not (snap / "config.json").exists():
        return False
    files = list(snap.iterdir())
    weights = [f for f in files if f.suffix in (".safetensors", ".npz")]
    if not weights or not all(f.exists() for f in files):  # exists() is False for a broken link
        return False
    for index in snap.glob("*.safetensors.index.json"):
        import json
        try:
            shards = set(json.loads(index.read_text())["weight_map"].values())
        except (ValueError, KeyError):
            return False
        if not all((snap / s).exists() for s in shards):
            return False
    return True


def _files(repo_dir: Path) -> set[Path]:
    """The real files a model folder uses: its own files plus any shared blobs its links
    point to (newer Hugging Face versions keep blobs in one shared folder)."""
    out = set()
    if repo_dir.exists():
        for f in repo_dir.rglob("*"):
            if f.is_symlink():
                t = f.resolve()
                if t.is_file() and MODELS_DIR in t.parents:
                    out.add(t)
            elif f.is_file():
                out.add(f)
    return out


def disk_size(repo: str) -> int:
    if not downloadable(repo):
        return 0
    return sum(f.stat().st_size for f in _files(_repo_dir(repo)))


def sweep() -> int:
    """Delete shared blobs that no model links to any more. Returns bytes freed.
    Only touches blob files (named by their hash); Hugging Face's own markers, manifests
    and locks are left alone. Never call it while a download is running."""
    shared = MODELS_DIR / "blobs"
    if not shared.exists():
        return 0
    used = set()
    for d in MODELS_DIR.glob("models--*"):
        used |= _files(d)
    freed = 0
    for f in shared.rglob("*"):
        if f.is_file() and BLOB_NAME.fullmatch(f.name) and f not in used:
            freed += f.stat().st_size
            f.unlink(missing_ok=True)
    return freed


def delete(repo: str, sweep_blobs: bool = True) -> int:
    """Remove a model and every file only it used. Returns bytes freed."""
    if not downloadable(repo):
        return 0
    d = _repo_dir(repo)
    before = disk_size(repo)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    if sweep_blobs:
        sweep()
    return before


def _materialize(repo_dir: Path, shared_root: Path):
    """Some Hugging Face caches keep the real files in a shared hub/blobs folder and
    put only links inside each model folder. Move each linked file into the model's own
    blobs folder so the model is self-contained. Also clears interrupted downloads."""
    blobs = repo_dir / "blobs"
    if not blobs.exists():
        return
    for f in blobs.iterdir():
        if f.name.endswith(".incomplete"):
            f.unlink(missing_ok=True)
        elif f.is_symlink():
            link = Path(f.readlink())
            # links are relative to the model folder's old place inside shared_root
            target = (shared_root / repo_dir.name / "blobs" / link).resolve()
            if target.is_file():
                f.unlink()
                target.rename(f)


def adopt_shared_cache():
    """One-time move of Sayo's catalog models from the shared Hugging Face cache into
    Sayo's folder (a rename on the same disk, so it is instant and nothing re-downloads).
    Models that aren't in Sayo's catalog are left alone."""
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for m in CATALOG:
        src, dst = _repo_dir(m["id"], SHARED_CACHE), _repo_dir(m["id"])
        if src.exists() and not dst.exists():
            try:
                src.rename(dst)
                print(f"[sayo] moved {m['id']} into {MODELS_DIR}")
            except OSError as e:
                print(f"[sayo] could not move {m['id']}: {e}")
                continue
        if dst.exists():
            _materialize(dst, SHARED_CACHE)


class Downloads:
    """Background downloads with progress. progress(repo, done_bytes, total_bytes) and
    finished(repo, error_or_None) are called from the download thread."""

    def __init__(self, progress, finished):
        self.progress, self.finished = progress, finished
        self.active: dict[str, dict] = {}

    def start(self, repo: str):
        if repo in self.active:
            return
        self.active[repo] = {"done": 0, "total": int(BY_ID.get(repo, {}).get("size_gb", 1) * 1e9)}
        threading.Thread(target=self._run, args=(repo,), daemon=True, name=f"dl-{repo}").start()

    def _run(self, repo):
        from huggingface_hub import HfApi, snapshot_download

        info = self.active[repo]
        error = None
        try:
            try:
                meta = HfApi().model_info(repo, files_metadata=True)
                info["total"] = sum((f.size or 0) for f in meta.siblings) or info["total"]
            except Exception:  # noqa: BLE001 - keep the catalog estimate
                pass
            stop = threading.Event()

            def watch():
                d = _repo_dir(repo)
                while not stop.wait(0.5):
                    if d.exists():
                        # blobs plus in-progress .incomplete files (which get renamed as
                        # they finish, so a file can vanish mid-count)
                        total = 0
                        for f in d.rglob("*"):
                            try:
                                if f.is_file() and not f.is_symlink():
                                    total += f.stat().st_size
                            except OSError:
                                pass
                        info["done"] = total
                    self.progress(repo, info["done"], info["total"])

            w = threading.Thread(target=watch, daemon=True)
            w.start()
            try:
                snapshot_download(repo, cache_dir=str(MODELS_DIR))
            finally:
                stop.set()
                w.join(1)
            info["done"] = info["total"]
            self.progress(repo, info["done"], info["total"])
        except Exception as e:  # noqa: BLE001
            error = str(e) or type(e).__name__
        finally:
            self.active.pop(repo, None)
            self.finished(repo, error)


