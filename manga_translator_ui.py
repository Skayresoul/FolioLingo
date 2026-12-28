from pathlib import Path
import re
from tempfile import TemporaryDirectory

import streamlit as st

from manga_translator.backend import LocalChat
from manga_translator.cli import LANGUAGES, OUTPUT, ocr_code, source_path
from manga_translator.lettering import export_text_pdf
from manga_translator.source import read_source
from manga_translator.translate import Translator, plain_text
from manga_translator.web_languages import STRINGS, UI_LANGUAGES, interface_language

st.set_page_config(page_title="FolioLingo", page_icon=":material/translate:", layout="wide")

@st.cache_data(ttl=600, max_entries=4, show_spinner=False)
def make_pdf(pages):
    with TemporaryDirectory() as directory:
        file = Path(directory) / "text.pdf"
        export_text_pdf(pages, file)
        return file.read_bytes()

def store_edit(number, key):
    st.session_state.result[number] = st.session_state[key]
    st.session_state.illustrated = None

def review_notes(messages, category):

    notes = []
    for message in messages:
        loc = re.match(r"Стр\. (\d+)(?:, реплика (\d+))?", message)
        label = "no_text" if "текст не найден" in message else category
        notes.append((label, loc.groups() if loc else ()))
    return notes

def show_notes(notes):
    if notes:
        with st.expander(f"{t['review']} · {len(notes)}"):
            for label, location in notes:
                page = f"{t['page']} {location[0]}" if location else ""
                line = f" · #{location[1]}" if location and location[1] else ""
                st.text(f"{page}{line} — {t[label]}" if page else t[label])

def read_document(path, pages, direction, ocr, source, notices, bar):
    options = dict(
        direction=direction,
        ocr_language=ocr_code(source, ocr),
        notice=notices.append,
        progress=lambda n, i, count: bar.progress(.35 * (i-1) / count, f"{t['reading']} · {i}/{count}"),
    )
    if not pages.strip() and (path.is_dir() or path.suffix.lower() not in (".txt", ".md", ".json")):
        from manga_translator.layout import read_layout

        if ocr.casefold() == "rapid":
            options["ocr_language"] = "rapid"
        return read_layout(path, **options)
    return read_source(path, pages=pages, **options), None

def build_illustrated(translated, font):
    for (number, text), page in zip(translated, state.layout["pages"]):
        if text.strip() and len(text.replace("\r\n", "\n").replace("\r", "\n").split("\n")) != len(page["groups"]):
            st.error(f"{t['missing_rows']} {number}. {t['layout_hint']}")
            return
    notes = []
    bar = st.progress(0, t["compose"])
    try:
        from manga_translator.bubbles import export_bubbles

        with TemporaryDirectory() as directory:
            target = Path(directory) / "translation.pdf"
            export_bubbles(
                state.original_path, target, state.layout, translated, language=state.translated_to,
                font=font, notice=notes.append,
                progress=lambda i, n: bar.progress((i-1) / n, f"{t['compose']} · {i}/{n}"),
            )
            state.illustrated = (font, target.read_bytes(), review_notes(notes, "check_pdf"))
    except (OSError, ValueError, RuntimeError, ImportError):
        st.error(t["layout_error"])
    finally:
        bar.empty()

state = st.session_state
state.setdefault("result", {})
state.setdefault("edition", 0)
state.setdefault("notes", [])
state.setdefault("layout", None)
state.setdefault("workspace", None)
state.setdefault("original_path", None)
state.setdefault("illustrated", None)
state.setdefault("interface", interface_language(st.context.locale))
t = STRINGS[state.interface]

with st.container(horizontal=True, vertical_alignment="center"):
    st.title("FolioLingo")
    st.selectbox(t["interface"], list(UI_LANGUAGES), format_func=UI_LANGUAGES.get,
                 key="interface", width=225)
st.caption(t["local"] + "  ·  Local LLM")
mode = st.segmented_control(t["source"], ["text", "file", "path"], default="text",
                            format_func=t.get, required=True, key="mode", label_visibility="collapsed")
left, right = st.columns(2, gap="large")
codes = list(LANGUAGES.values())
with left:
    source = st.selectbox(t["from_lang"], ["auto", *codes], format_func=lambda code: t.get(code, code),
                          accept_new_options=True, key="source_lang", help=t["unknown_language"])
with right:
    target = st.selectbox(t["to_lang"], codes, format_func=lambda code: t.get(code, code),
                          accept_new_options=True, key="target_lang", help=t["unknown_language"])

left, right = st.columns(2, gap="large")
with left:
    text, upload, local = "", None, ""
    if mode == "text":
        text = st.text_area(t["source"], height=290, key="original_text", placeholder=t["input"])
    elif mode == "file":
        upload = st.file_uploader(t["file"], key="source_upload", type=[
            "txt", "md", "json", "pdf", "cbz", "zip", "png", "jpg", "jpeg", "jpe", "jfif",
            "webp", "bmp", "tif", "tiff"])
    else:
        local = st.text_input(t["path"], placeholder="~/Documents/chapter.cbz", key="source_path")
    pages, direction, ocr = "", "rtl", "auto"
    if mode != "text":
        pages = st.text_input(t["pages"], placeholder=t["range"], key="pages", help=t["range_hint"])
        st.caption(t["range_hint"] if pages.strip() else t["scan_hint"])
    with st.expander(t["settings"], icon=":material/tune:"):
        terms = st.text_area(t["terms"], placeholder=t["term_hint"], max_chars=2400,
                             key="glossary", help=t["glossary_hint"])
        polish = st.toggle(t["polish"], value=True, key="polish", help=t["polish_hint"])
        cache = st.toggle(t["cache"], value=True, key="cache")
        if mode != "text":
            direction = st.selectbox(t["direction"], ["rtl", "ltr"], format_func=t.get, key="direction")
            ocr = st.text_input("OCR", value="auto", key="ocr",
                                help=t["ocr_hint"] + " · rapid — RapidOCR · jpn / rus+eng — Tesseract")
    if st.button(t["translate"], icon=":material/translate:", type="primary", key="translate",
                 disabled=not (text.strip() or upload is not None or local.strip())):
        notices = []
        bar = st.progress(0, t["reading"])
        workspace = path = layout = None
        error_key = "missing_file"
        try:
            if mode == "text":
                original = [(1, text)]
            else:
                if upload is not None:
                    workspace = TemporaryDirectory()
                    path = Path(workspace.name) / ("chapter" + Path(upload.name).suffix)
                    path.write_bytes(upload.getbuffer())
                else:
                    path = source_path(local)
                original, layout = read_document(path, pages, direction, ocr, source, notices, bar)
            if not any(value.strip() for _, value in original):
                error_key = "no_text"
                raise ValueError
            error_key = "engine_error"
            job = Translator(LocalChat(), source=source, target=target, glossary=terms, polish=polish,
                             cache=OUTPUT / ".cache" if cache else None)
            with st.spinner(t["result"] + "…"):
                result = job.translate(original, progress=lambda n, i, total: bar.progress(
                    .35 + .65 * (i-1) / total, f"{t['result']} · {i}/{total}"))
            state.edition += 1
            state.result = dict(result)
            state.source_pages = dict(original)
            state.notes = review_notes(notices, "check_ocr") + review_notes(job.warnings, "check_text")
            state.translated_to = target
            state.illustrated = None
            state.layout = layout
            state.original_path = path if layout else None

            if state.workspace is not None:
                state.workspace.cleanup()
            state.workspace = None
            if layout is not None:
                state.workspace, workspace = workspace, None
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            if error_key == "missing_file":
                if "Tesseract" in str(exc) or "OCR" in str(exc):
                    error_key = "ocr_error"
                elif pages and isinstance(exc, ValueError):
                    error_key = "page_error"
            st.error(t[error_key])
        finally:
            if workspace is not None:
                workspace.cleanup()
            bar.empty()

with right:
    if not state.result:
        st.text_area(t["result"], height=290, placeholder=t["empty"], disabled=True)
    else:
        numbers = list(state.result)
        number = numbers[0]
        if len(numbers) > 1:
            number = st.selectbox(t["page"], numbers, key=f"page-{state.edition}")
        edit = f"translation-{state.edition}-{number}"
        state.setdefault(edit, state.result[number])
        language = t.get(state.translated_to, state.translated_to)
        st.text_area(f"{t['result']} · {language}", key=edit, height=290,
                     on_change=store_edit, args=(number, edit))
        show_notes(state.notes)
        if state.original_path or len(numbers) > 1 or mode != "text":
            with st.expander(t["source"]):
                st.text(state.source_pages[number])
        translated = list(state.result.items())
        with st.container(horizontal=True):
            st.download_button("TXT", plain_text(translated).encode("utf-8-sig"),
                               "translation.txt", "text/plain", icon=":material/download:",
                               help=t["download"], on_click="ignore")
            try:
                st.download_button(t["plain_pdf"], make_pdf(translated), "translation.pdf",
                                   "application/pdf", icon=":material/picture_as_pdf:",
                                   help=t["download"], on_click="ignore")
            except (ValueError, RuntimeError, OSError):
                st.caption(t["missing_pdf"])
        if state.layout is not None:
            with st.container(border=True):
                st.caption(t["layout_hint"] + " " + t["blank_hint"])
                font = st.selectbox(t["brush"], ["comic", "bold", "classic"],
                                    format_func=t.get, key="illustrated_font")
                if not state.illustrated or state.illustrated[0] != font:
                    if st.button(t["save_bubbles"], icon=":material/auto_stories:", key="compose"):
                        build_illustrated(translated, font)
                if state.illustrated and state.illustrated[0] == font:
                    st.download_button(t["illustrated"], state.illustrated[1], "translation-illustrated.pdf",
                                       "application/pdf", icon=":material/download:",
                                       help=t["download"], on_click="ignore")
                    show_notes(state.illustrated[2])
