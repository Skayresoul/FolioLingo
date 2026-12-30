use super::*;
use serde_json::json;
use std::{fs, io::Write};

#[derive(Deserialize)]
struct Reading {
    items: Vec<Page>,
    layout: Value,
    #[serde(default)]
    notes: Vec<String>,
    #[serde(default)]
    glossary: String,
}

fn validate(doc: &Reading) -> Result<(), String> {
    let pages = doc.layout["pages"]
        .as_array()
        .ok_or("Missing page layout")?;
    if pages.is_empty()
        || pages.len() != doc.items.len()
        || pages
            .iter()
            .zip(&doc.items)
            .enumerate()
            .any(|(i, (layout, item))| {
                item.number != i + 1
                    || layout["number"] != item.number
                    || !layout["groups"].is_array()
            })
    {
        return Err("Mismatched pages or missing layout".into());
    }
    Ok(())
}

fn save(path: &Path, value: Value) -> Result<(), String> {
    if path
        .extension()
        .is_none_or(|e| !e.eq_ignore_ascii_case("json"))
    {
        return Err("Expected a JSON review file".into());
    }
    let mut file =
        tempfile::NamedTempFile::new_in(path.parent().unwrap()).map_err(|e| e.to_string())?;
    {
        let mut writer = std::io::BufWriter::new(&mut file);
        serde_json::to_writer(&mut writer, &value).map_err(|e| e.to_string())?;
        writer.flush().map_err(|e| e.to_string())?;
    }
    file.persist_noclobber(path)
        .map_err(|e| e.error.to_string())?;
    Ok(())
}

fn read(path: &Path) -> Result<Reading, String> {
    let doc: Reading = serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    validate(&doc)?;
    Ok(doc)
}

pub fn run(root: &Path, args: &[PathBuf]) -> Result<(), String> {
    let [mode, input, output, first, second] = args else {
        return Err("Incorrect arguments".into());
    };
    if output.exists() {
        return Err("Output already exists".into());
    }
    let cancel = AtomicBool::new(false);
    let server = Mutex::new(server::Server::new(root.to_owned()));
    let notify = |msg: String| eprintln!("{msg}");
    if mode == Path::new("--letter") {
        let doc = read(first)?;
        if !output
            .extension()
            .is_some_and(|v| v.eq_ignore_ascii_case("pdf"))
        {
            return Err("Expected PDF".into());
        }
        let scratch = tempfile::tempdir_in(output.parent().unwrap()).map_err(|e| e.to_string())?;
        let tmp = tempfile::TempPath::try_from_path(scratch.path().join("book.pdf"))
            .map_err(|e| e.to_string())?;
        let job = Work::Bubbles {
            output: Some(tmp.to_path_buf()),
            original: input.clone(),
            pages: doc.items,
            layout: Arc::new(doc.layout),
            target: second.to_string_lossy().into_owned(),
            lettering: jobs::Lettering::default(),
        };
        let Output::Saved(_, notes, _) = job.run(root, &server, &cancel, notify)? else {
            return Err("Missing PDF".into());
        };
        tmp.persist_noclobber(output)
            .map_err(|e| e.error.to_string())?;
        for note in notes {
            eprintln!("{note}")
        }
        return Ok(());
    }
    let from = first.to_string_lossy().into_owned();
    let to = second.to_string_lossy().into_owned();
    let doc = if input
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("json"))
    {
        read(input)?
    } else {
        let Output::Opened(_, items, notes, Some(layout)) =
            Work::Open(input.clone(), from.clone()).run(root, &server, &cancel, notify)?
        else {
            return Err("Missing layout".into());
        };
        Reading {
            items,
            notes,
            layout,
            glossary: String::new(),
        }
    };
    let opts = jobs::Settings {
        from,
        to: to.clone(),
        polish: false,
        glossary: doc.glossary,
        lettering: jobs::Lettering::default(),
    };
    if !output
        .extension()
        .is_some_and(|e| e.eq_ignore_ascii_case("json"))
    {
        return Err("Expected a JSON review file".into());
    }
    let partial = output.with_extension("hy-mt3.partial.json");
    let state = translate::Checkpoint::recover(&partial)?;
    let job = Work::Translate(doc.items.clone(), opts, None, Arc::new(Mutex::new(state)));
    let Output::Translated {
        pages,
        notes,
        elapsed,
        ..
    } = job.run(root, &server, &cancel, notify)?
    else {
        return Err("Missing translation".into());
    };
    save(
        output,
        json!({"items":pages,"source":doc.items,"layout":doc.layout,"ocr_notes":doc.notes,"notes":notes,
            "target":to,"elapsed":elapsed,"engine":"Hy-MT3-7B-Q4_K_M"}),
    )?;
    let _ = fs::remove_file(&partial);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_inconsistent_review_and_prevents_overwrite() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("review.json");
        let one = json!({"items":[{"number":1,"text":"ABC"}],"layout":{"pages":[{"number":1,"groups":[]}] }});
        save(&path, one).unwrap();
        assert!(read(&path).is_ok());
        assert!(save(&path, json!({})).is_err());
        let mut doc = read(&path).unwrap();
        doc.items[0].number = 2;
        assert!(validate(&doc).is_err());
    }
}
