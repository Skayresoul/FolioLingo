use super::Checkpoint;
use std::{
    fs,
    hash::{DefaultHasher, Hash, Hasher},
    io::{self, Write},
    path::PathBuf,
    ptr::{null, null_mut},
};
use windows_sys::Win32::{
    Foundation::LocalFree,
    Security::Cryptography::{
        CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB,
    },
};

#[derive(Clone, PartialEq)]
pub(crate) struct Recovery(PathBuf);

fn protected(mut data: Vec<u8>, encrypt: bool) -> io::Result<Vec<u8>> {
    if data.is_empty() {
        return Err(io::ErrorKind::InvalidData.into());
    }
    let input = CRYPT_INTEGER_BLOB {
        cbData: data
            .len()
            .try_into()
            .map_err(|_| io::ErrorKind::InvalidData)?,
        pbData: data.as_mut_ptr(),
    };
    let mut result = CRYPT_INTEGER_BLOB::default();
    // DPAPI owns the output until LocalFree. No plaintext staging file is needed.
    unsafe {
        let ok = if encrypt {
            CryptProtectData(
                &input,
                null(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut result,
            )
        } else {
            CryptUnprotectData(
                &input,
                null_mut(),
                null(),
                null(),
                null(),
                CRYPTPROTECT_UI_FORBIDDEN,
                &mut result,
            )
        };
        if ok == 0 || result.pbData.is_null() {
            return Err(io::Error::last_os_error());
        }
        let bytes = std::slice::from_raw_parts(result.pbData, result.cbData as usize).to_vec();
        LocalFree(result.pbData.cast());
        Ok(bytes)
    }
}

pub(super) fn replace_checkpoint(
    mut tmp: tempfile::NamedTempFile,
    path: &std::path::Path,
) -> io::Result<()> {
    let mut delays = [25, 50, 100, 200, 400].into_iter();
    loop {
        match tmp.persist(path) {
            Ok(_) => return Ok(()),
            Err(err) if matches!(err.error.raw_os_error(), Some(5 | 32 | 33)) => {
                let Some(ms) = delays.next() else {
                    return Err(err.error);
                };
                tmp = err.file;
                std::thread::sleep(std::time::Duration::from_millis(ms));
            }
            Err(err) => return Err(err.error),
        }
    }
}

impl Recovery {
    pub(crate) fn for_book(
        stamp: &str,
        from: &str,
        to: &str,
        glossary: &str,
        polish: bool,
    ) -> Option<Self> {
        if stamp.len() != 64 || !stamp.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        let root = PathBuf::from(std::env::var_os("LOCALAPPDATA")?);
        if !root.is_absolute() {
            return None;
        }
        let mut key = DefaultHasher::new();
        (from.trim(), to.trim(), glossary.trim(), polish).hash(&mut key);
        let name = format!("hy3-{stamp}-{:016x}.dat", key.finish());
        Some(Self(root.join("FolioLingo").join("Recovery").join(name)))
    }

    pub(crate) fn attach(&self, checkpoint: &mut Checkpoint) {
        if checkpoint.recovery.as_ref() != Some(self) || checkpoint.completed() == 0 {
            *checkpoint = fs::read(&self.0)
                .ok()
                .and_then(|data| protected(data, false).ok())
                .and_then(|bytes| serde_json::from_slice::<Checkpoint>(&bytes).ok())
                .filter(Checkpoint::valid_order)
                .unwrap_or_default();
            checkpoint.recovery = Some(self.clone());
        }
    }

    pub(super) fn save(&self, checkpoint: &Checkpoint) -> io::Result<()> {
        let dir = self.0.parent().ok_or(io::ErrorKind::InvalidInput)?;
        fs::create_dir_all(dir)?;
        let bytes = protected(serde_json::to_vec(checkpoint)?, true)?;
        let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
        tmp.write_all(&bytes)?;
        tmp.as_file().sync_data()?;
        replace_checkpoint(tmp, &self.0)
    }

    pub(crate) fn clear(self) {
        let _ = fs::remove_file(self.0);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{translate::resume, Page};

    #[test]
    fn brief_reader_lock_does_not_lose_a_checkpoint() {
        use std::os::windows::fs::OpenOptionsExt;
        let temp = tempfile::tempdir().unwrap();
        let file = temp.path().join("progress.dat");
        fs::write(&file, b"old").unwrap();
        let mut tmp = tempfile::NamedTempFile::new_in(temp.path()).unwrap();
        tmp.write_all(b"new").unwrap();
        let lock = fs::OpenOptions::new()
            .read(true)
            .share_mode(1)
            .open(&file)
            .unwrap();
        std::thread::scope(|scope| {
            scope.spawn(move || {
                std::thread::sleep(std::time::Duration::from_millis(60));
                drop(lock);
            });
            replace_checkpoint(tmp, &file).unwrap();
        });
        assert_eq!(fs::read(file).unwrap(), b"new");
    }

    #[test]
    fn interrupted_book_survives_restart_under_current_windows_account() {
        let temp = tempfile::tempdir().unwrap();
        let file = temp.path().join("progress.dat");
        let cache = Recovery(file.clone());
        let pages = [
            Page {
                number: 1,
                text: "Private first page".into(),
            },
            Page {
                number: 2,
                text: "Another page".into(),
            },
        ];
        let options = ("en", "ru", "Private glossary", false);
        let mut initial = Checkpoint::default();
        cache.attach(&mut initial);
        let mut seen = 0;
        assert!(resume(
            &pages,
            options,
            &mut initial,
            |_, _| {
                seen += 1;
                if seen == 1 {
                    Ok(r#"{"lines":{"1":"Первая страница"}}"#.into())
                } else {
                    Err("interrupted".into())
                }
            },
            |_, _| {}
        )
        .is_err());
        drop(initial);
        let disk = fs::read(&file).unwrap();
        assert!(!disk.windows(7).any(|part| part == b"Private"));
        assert!(serde_json::from_slice::<Checkpoint>(&disk).is_err());
        let mut fresh = Checkpoint::default();
        cache.attach(&mut fresh);
        assert_eq!(fresh.completed(), 1);
        let (out, _) = resume(
            &pages,
            options,
            &mut fresh,
            |_, q| {
                assert!(q.contains("Первая страница"));
                Ok(r#"{"lines":{"1":"Ещё страница"}}"#.into())
            },
            |i, _| assert_eq!(i, 2),
        )
        .unwrap();
        assert_eq!(out[0].text, "Первая страница");
        assert_eq!(out[1].text, "Ещё страница");
        cache.attach(&mut fresh);
        assert_eq!(fresh.completed(), 2);
        assert!(resume(
            &pages,
            ("en", "ru", "new glossary", false),
            &mut fresh,
            |_, _| Err("stop".into()),
            |i, _| assert_eq!(i, 1)
        )
        .is_err());
        fs::write(&file, b"broken").unwrap();
        cache.attach(&mut fresh);
        assert_eq!(fresh.completed(), 0);
        cache.clear();
        assert!(!file.exists());
    }

    #[test]
    fn only_hexadecimal_stamps_can_name_recovery_files() {
        let name = |s: &str, to: &str| Recovery::for_book(s, "auto", to, "", false);
        assert!(name(&format!("../{}", "a".repeat(61)), "ru").is_none());
        assert!(name("", "ru").is_none());
        if std::env::var_os("LOCALAPPDATA").is_some() {
            let stamp = "a".repeat(64);
            assert!(name(&stamp, "ru").is_some());
            assert!(name(&stamp, "ja") != name(&stamp, "ru"));
        }
    }
}
