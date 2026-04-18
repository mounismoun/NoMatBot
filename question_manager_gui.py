from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import tkinter as tk
from tkinter import messagebox, ttk

from yt_dlp import YoutubeDL


ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
DEFAULT_QUESTION_PACK = "jpop"

TITLE_SPLIT_PATTERNS = [
    " - ",
    " / ",
    " | ",
]


@dataclass
class DraftQuestion:
    questionid: str
    id: str
    composer: str
    title: str
    aliases: list[str]
    youtube_url: str
    cached_file_path: str = ""

    def display_label(self) -> str:
        title = self.title or "(no title)"
        composer = self.composer or "unknown"
        return f"[{self.questionid}] {self.id} | {composer} - {title}"

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id.strip(),
            "composer": self.composer.strip(),
            "title": self.title.strip(),
            "aliases": [alias.strip() for alias in self.aliases if alias.strip()],
            "youtube_url": self.youtube_url.strip(),
            "cached_file_path": self.cached_file_path.strip(),
        }


def questions_file_for(questionid: str) -> Path:
    return DATA_DIR / questionid / "questions.json"


def load_question_document(path: Path) -> tuple[str, list[dict[str, Any]]]:
    folder_questionid = path.parent.name
    if not path.exists():
        return folder_questionid, []

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"{path} is not valid JSON: {exc}") from exc

    if isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
        return folder_questionid, items

    if not isinstance(payload, dict):
        raise RuntimeError(f"{path} must contain an object or array.")

    questionid = str(payload.get("questionid") or folder_questionid).strip() or folder_questionid
    raw_items = payload.get("questions")
    if not isinstance(raw_items, list):
        raise RuntimeError(f"{path} must contain a 'questions' array.")
    items = [item for item in raw_items if isinstance(item, dict)]
    return questionid, items


def load_all_existing_questions() -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    for path in sorted(DATA_DIR.glob("*/questions.json")):
        questionid, items = load_question_document(path)
        for item in items:
            normalized = dict(item)
            normalized["questionid"] = questionid
            questions.append(normalized)
    return questions


def save_questions_for_pack(questionid: str, payload: list[dict[str, Any]]) -> None:
    path = questions_file_for(questionid)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(".json.tmp")
    document = {
        "questionid": questionid,
        "questions": payload,
    }
    temp_path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    temp_path.replace(path)


def next_question_id(existing_ids: set[str], questionid: str) -> str:
    prefix = (questionid.strip() or DEFAULT_QUESTION_PACK)
    max_number = 0
    for question_id in existing_ids:
        match = re.fullmatch(rf"{re.escape(prefix)}-(\d+)", question_id)
        if match:
            max_number = max(max_number, int(match.group(1)))
    candidate = max_number + 1
    while True:
        generated = f"{prefix}-{candidate:03d}"
        if generated not in existing_ids:
            existing_ids.add(generated)
            return generated
        candidate += 1


def normalize_aliases(raw_value: str) -> list[str]:
    pieces = re.split(r"[\n,]", raw_value)
    return [piece.strip() for piece in pieces if piece.strip()]


def split_title_metadata(video_title: str) -> tuple[str, str]:
    cleaned = re.sub(r"\s+", " ", video_title).strip()
    for pattern in TITLE_SPLIT_PATTERNS:
        if pattern in cleaned:
            left, right = cleaned.split(pattern, 1)
            return left.strip(), right.strip()
    return "", cleaned


def is_playlist_url(url: str) -> bool:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    return "list" in query


def extract_entries(url: str) -> list[dict[str, str]]:
    options = {
        "quiet": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "noplaylist": False,
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)

    if info is None:
        return []

    if info.get("_type") == "playlist":
        entries: list[dict[str, str]] = []
        for entry in info.get("entries") or []:
            if not entry:
                continue
            webpage_url = entry.get("url") or entry.get("webpage_url")
            if webpage_url and not str(webpage_url).startswith("http"):
                webpage_url = f"https://www.youtube.com/watch?v={webpage_url}"
            if not webpage_url:
                continue
            entries.append(
                {
                    "title": str(entry.get("title") or ""),
                    "url": str(webpage_url),
                }
            )
        return entries

    webpage_url = info.get("webpage_url") or url
    return [{"title": str(info.get("title") or ""), "url": str(webpage_url)}]


class QuestionManagerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("NoMatBot Question Manager")
        self.root.geometry("1120x720")

        self.existing_questions = load_all_existing_questions()
        self.working_ids = {str(item.get("id", "")) for item in self.existing_questions}
        self.drafts: list[DraftQuestion] = []
        self.current_index: int | None = None

        self.url_var = tk.StringVar()
        self.questionid_var = tk.StringVar(value=DEFAULT_QUESTION_PACK)
        self.id_var = tk.StringVar()
        self.composer_var = tk.StringVar()
        self.title_var = tk.StringVar()
        self.youtube_var = tk.StringVar()
        self.cached_var = tk.StringVar()
        self.status_var = tk.StringVar(value="Ready")

        self._build_ui()
        self._refresh_list()

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        top_bar = ttk.Frame(container)
        top_bar.pack(fill=tk.X, pady=(0, 12))

        ttk.Label(top_bar, text="YouTube / Playlist URL").pack(side=tk.LEFT)
        url_entry = ttk.Entry(top_bar, textvariable=self.url_var, width=88)
        url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(12, 8))
        url_entry.bind("<Return>", lambda _: self.load_from_url())
        ttk.Button(top_bar, text="Load", command=self.load_from_url).pack(side=tk.LEFT)
        ttk.Button(top_bar, text="Load Existing Pack", command=self.load_existing_pack).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        content = ttk.Panedwindow(container, orient=tk.HORIZONTAL)
        content.pack(fill=tk.BOTH, expand=True)

        left_pane = ttk.Frame(content, padding=(0, 0, 12, 0))
        right_pane = ttk.Frame(content)
        content.add(left_pane, weight=1)
        content.add(right_pane, weight=2)

        ttk.Label(left_pane, text="Loaded Drafts").pack(anchor=tk.W)
        self.listbox = tk.Listbox(left_pane, exportselection=False)
        self.listbox.pack(fill=tk.BOTH, expand=True, pady=(8, 8))
        self.listbox.bind("<<ListboxSelect>>", self._on_select)

        left_buttons = ttk.Frame(left_pane)
        left_buttons.pack(fill=tk.X)
        ttk.Button(left_buttons, text="Remove Selected", command=self.remove_selected).pack(
            side=tk.LEFT
        )
        ttk.Button(left_buttons, text="Clear Drafts", command=self.clear_drafts).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        form = ttk.Frame(right_pane)
        form.pack(fill=tk.BOTH, expand=True)

        self._add_labeled_entry(form, "Question Pack ID", self.questionid_var, 0)
        self._add_labeled_entry(form, "Question ID", self.id_var, 1, readonly=True)
        self._add_labeled_entry(form, "Composer", self.composer_var, 2)
        self._add_labeled_entry(form, "Title", self.title_var, 3)
        self._add_labeled_entry(form, "YouTube URL", self.youtube_var, 4)
        self._add_labeled_entry(form, "Cached File Path", self.cached_var, 5, readonly=True)

        ttk.Label(form, text="Accepted Keywords").grid(row=6, column=0, sticky=tk.NW, pady=(10, 0))
        self.aliases_text = tk.Text(form, height=8, width=60)
        self.aliases_text.grid(row=6, column=1, sticky=tk.NSEW, pady=(10, 0))
        ttk.Label(
            form,
            text="쉼표 또는 줄바꿈으로 정답 허용 키워드를 나눠 입력하세요.",
        ).grid(row=7, column=1, sticky=tk.W, pady=(4, 0))

        form.grid_columnconfigure(1, weight=1)
        form.grid_rowconfigure(6, weight=1)

        action_bar = ttk.Frame(right_pane)
        action_bar.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(action_bar, text="현재 초안 반영", command=self.apply_changes).pack(side=tk.LEFT)
        ttk.Button(action_bar, text="questions.json 저장", command=self.save_all).pack(
            side=tk.LEFT, padx=(8, 0)
        )

        status_bar = ttk.Label(container, textvariable=self.status_var, anchor=tk.W)
        status_bar.pack(fill=tk.X, pady=(12, 0))

    def _add_labeled_entry(
        self,
        parent: ttk.Frame,
        label: str,
        variable: tk.StringVar,
        row: int,
        *,
        readonly: bool = False,
    ) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=tk.W, pady=(0, 10))
        state = "readonly" if readonly else "normal"
        entry = ttk.Entry(parent, textvariable=variable, width=80, state=state)
        entry.grid(row=row, column=1, sticky=tk.EW, pady=(0, 10))

    def load_from_url(self) -> None:
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Missing URL", "Please enter a YouTube or playlist URL.")
            return

        try:
            raw_entries = extract_entries(url)
        except Exception as exc:
            messagebox.showerror("Load Failed", str(exc))
            self.status_var.set("Failed to load metadata.")
            return

        if not raw_entries:
            messagebox.showwarning("No Entries", "No video entries were found.")
            return

        added_count = 0
        default_questionid = self.questionid_var.get().strip() or DEFAULT_QUESTION_PACK
        for entry in raw_entries:
            title_text = entry["title"].strip()
            composer, song_title = split_title_metadata(title_text)
            draft = DraftQuestion(
                questionid=default_questionid,
                id=next_question_id(self.working_ids, default_questionid),
                composer=composer,
                title=song_title,
                aliases=[],
                youtube_url=entry["url"].strip(),
            )
            self.drafts.append(draft)
            added_count += 1

        self._refresh_list()
        first_index = len(self.drafts) - added_count
        if self.drafts:
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(first_index)
            self._load_index(first_index)
        mode_label = "playlist" if is_playlist_url(url) else "video"
        self.status_var.set(f"Loaded {added_count} item(s) from {mode_label}.")

    def load_existing_pack(self) -> None:
        questionid = self.questionid_var.get().strip() or DEFAULT_QUESTION_PACK
        target_path = questions_file_for(questionid)
        if not target_path.exists():
            messagebox.showwarning(
                "Pack Not Found",
                f"No questions.json exists for '{questionid}'.",
            )
            return

        try:
            loaded_questionid, items = load_question_document(target_path)
        except RuntimeError as exc:
            messagebox.showerror("Load Failed", str(exc))
            self.status_var.set("Failed to load existing pack.")
            return

        existing_draft_ids = {draft.id for draft in self.drafts}
        added_count = 0
        for item in items:
            question_id = str(item.get("id", "")).strip()
            if not question_id or question_id in existing_draft_ids:
                continue
            draft = DraftQuestion(
                questionid=loaded_questionid,
                id=question_id,
                composer=str(item.get("composer", "")).strip(),
                title=str(item.get("title", "")).strip(),
                aliases=[
                    str(alias).strip()
                    for alias in (item.get("aliases") or [])
                    if str(alias).strip()
                ],
                youtube_url=str(item.get("youtube_url", "")).strip(),
                cached_file_path=str(item.get("cached_file_path", "")).strip(),
            )
            self.drafts.append(draft)
            self.working_ids.add(question_id)
            existing_draft_ids.add(question_id)
            added_count += 1

        self._refresh_list()
        if added_count > 0:
            first_index = len(self.drafts) - added_count
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(first_index)
            self._load_index(first_index)
        self.status_var.set(
            f"Loaded {added_count} existing question(s) from '{loaded_questionid}'."
        )

    def _refresh_list(self) -> None:
        self.listbox.delete(0, tk.END)
        for draft in self.drafts:
            self.listbox.insert(tk.END, draft.display_label())

    def _on_select(self, _: Any) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return
        if self.current_index is not None:
            self._write_form_to_draft(self.current_index)
        self._load_index(selection[0])

    def _load_index(self, index: int) -> None:
        if index < 0 or index >= len(self.drafts):
            return
        draft = self.drafts[index]
        self.current_index = index
        self.questionid_var.set(draft.questionid)
        self.id_var.set(draft.id)
        self.composer_var.set(draft.composer)
        self.title_var.set(draft.title)
        self.youtube_var.set(draft.youtube_url)
        self.cached_var.set(draft.cached_file_path)
        self.aliases_text.delete("1.0", tk.END)
        self.aliases_text.insert("1.0", "\n".join(draft.aliases))

    def _write_form_to_draft(self, index: int) -> None:
        if index < 0 or index >= len(self.drafts):
            return
        draft = self.drafts[index]
        draft.questionid = self.questionid_var.get().strip() or DEFAULT_QUESTION_PACK
        draft.composer = self.composer_var.get().strip()
        draft.title = self.title_var.get().strip()
        draft.youtube_url = self.youtube_var.get().strip()
        draft.aliases = normalize_aliases(self.aliases_text.get("1.0", tk.END))
        self._refresh_list()
        self.listbox.selection_clear(0, tk.END)
        self.listbox.selection_set(index)

    def apply_changes(self) -> None:
        if self.current_index is None:
            messagebox.showinfo("No Selection", "Select a draft first.")
            return
        self._write_form_to_draft(self.current_index)
        self.status_var.set("Draft changes applied.")

    def remove_selected(self) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return
        index = selection[0]
        removed = self.drafts.pop(index)
        self.working_ids.discard(removed.id)
        self.current_index = None
        self._refresh_list()
        self._clear_form()
        self.status_var.set(f"Removed {removed.id}.")

    def clear_drafts(self) -> None:
        if not self.drafts:
            return
        if not messagebox.askyesno("Clear Drafts", "Remove all loaded drafts?"):
            return
        for draft in self.drafts:
            self.working_ids.discard(draft.id)
        self.drafts.clear()
        self.current_index = None
        self._refresh_list()
        self._clear_form()
        self.status_var.set("Cleared all drafts.")

    def _clear_form(self) -> None:
        self.questionid_var.set(DEFAULT_QUESTION_PACK)
        self.id_var.set("")
        self.composer_var.set("")
        self.title_var.set("")
        self.youtube_var.set("")
        self.cached_var.set("")
        self.aliases_text.delete("1.0", tk.END)

    def save_all(self) -> None:
        if self.current_index is not None:
            self._write_form_to_draft(self.current_index)

        if not self.drafts:
            messagebox.showinfo("Nothing To Save", "There are no drafts to save.")
            return

        seen_draft_ids: set[str] = set()
        duplicates: list[str] = []
        for draft in self.drafts:
            if draft.id in seen_draft_ids:
                duplicates.append(draft.id)
            seen_draft_ids.add(draft.id)
        if duplicates:
            messagebox.showerror(
                "Duplicate IDs",
                "These IDs are duplicated inside the current draft list:\n" + "\n".join(duplicates),
            )
            return

        grouped_new_items: dict[str, list[DraftQuestion]] = {}
        for draft in self.drafts:
            questionid = draft.questionid.strip()
            if not questionid:
                messagebox.showerror("Missing Question Pack ID", f"{draft.id} has no questionid.")
                return
            grouped_new_items.setdefault(questionid, []).append(draft)

        for questionid, draft_items in grouped_new_items.items():
            target_path = questions_file_for(questionid)
            existing_pack_items: list[dict[str, Any]] = []
            if target_path.exists():
                try:
                    _, existing_pack_items = load_question_document(target_path)
                except RuntimeError as exc:
                    messagebox.showerror("Save Failed", str(exc))
                    return

            merged_items: dict[str, dict[str, Any]] = {}
            ordered_ids: list[str] = []
            for item in existing_pack_items:
                item_id = str(item.get("id", "")).strip()
                if not item_id:
                    continue
                merged_items[item_id] = dict(item)
                ordered_ids.append(item_id)

            for draft in draft_items:
                payload = draft.to_payload()
                item_id = payload["id"]
                if item_id not in merged_items:
                    ordered_ids.append(item_id)
                merged_items[item_id] = payload

            final_payload = [merged_items[item_id] for item_id in ordered_ids if item_id in merged_items]
            save_questions_for_pack(questionid, final_payload)

        saved_count = len(self.drafts)
        self.drafts.clear()
        self.current_index = None
        self._refresh_list()
        self._clear_form()
        self.status_var.set(f"Saved {saved_count} question(s) into data/[questionid]/questions.json.")
        messagebox.showinfo("Saved", f"Saved {saved_count} question(s).")


def main() -> None:
    root = tk.Tk()
    QuestionManagerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
