use crate::words::{Word, WordLists};
use anyhow::{Context, Result, bail};
use memmap2::{Mmap, MmapOptions};
use rayon::prelude::*;
use std::fs::{self, File};
use std::io::{BufWriter, Write};
use std::path::Path;

const MAGIC: &[u8; 8] = b"WDFBMAT1";
const FORMAT_VERSION: u32 = 1;
const HEADER_LEN: usize = 8 + 4 + 4 + 4 + 32 + 32;

pub fn feedback_code(guess: Word, answer: Word) -> u8 {
    let mut marks = [0_u8; 5];
    let mut remaining = [0_u8; 26];

    for (position, mark) in marks.iter_mut().enumerate() {
        if guess.0[position] == answer.0[position] {
            *mark = 2;
        } else {
            remaining[answer.0[position] as usize] += 1;
        }
    }
    for (position, mark) in marks.iter_mut().enumerate() {
        if *mark != 0 {
            continue;
        }
        let letter = guess.0[position] as usize;
        if remaining[letter] > 0 {
            *mark = 1;
            remaining[letter] -= 1;
        }
    }

    let mut code = 0_u8;
    let mut multiplier = 1_u8;
    for mark in marks {
        code += mark * multiplier;
        multiplier *= 3;
    }
    code
}

pub fn pattern_digit(mut pattern: u8, position: usize) -> u8 {
    for _ in 0..position {
        pattern /= 3;
    }
    pattern % 3
}

pub fn pattern_text(mut pattern: u8) -> String {
    let symbols = [b'B', b'Y', b'G'];
    let mut output = [b'B'; 5];
    for item in &mut output {
        *item = symbols[(pattern % 3) as usize];
        pattern /= 3;
    }
    String::from_utf8(output.to_vec()).expect("feedback symbols are ASCII")
}

pub fn parse_pattern(value: &str) -> Result<u8> {
    let trimmed = value.trim();
    let normalized = trimmed
        .replace(['⬛', '⬜'], "B")
        .replace(['🟨', '🟦'], "Y")
        .replace(['🟩', '🟧'], "G");
    if normalized.chars().count() != 5 {
        bail!("feedback must have five tiles: {value:?}");
    }
    let mut code = 0_u8;
    let mut multiplier = 1_u8;
    for symbol in normalized.chars() {
        let mark = match symbol.to_ascii_uppercase() {
            'B' | '0' => 0,
            'Y' | '1' => 1,
            'G' | '2' => 2,
            _ => bail!("feedback uses B/Y/G, 0/1/2, or Wordle emoji: {value:?}"),
        };
        code += mark * multiplier;
        multiplier *= 3;
    }
    Ok(code)
}

enum MatrixBytes {
    Mapped(Mmap),
    Owned(Vec<u8>),
}

pub struct FeedbackMatrix {
    bytes: MatrixBytes,
    data_offset: usize,
    pub guess_count: usize,
    pub answer_count: usize,
}

impl FeedbackMatrix {
    pub fn ensure(path: &Path, words: &WordLists, jobs: usize) -> Result<()> {
        if path.exists() && Self::open(path, words).is_ok() {
            return Ok(());
        }
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }

        let total = words.guesses.len() * words.answers.len();
        let mut data = vec![0_u8; total];
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(jobs.max(1))
            .build()?;
        pool.install(|| {
            data.par_chunks_mut(words.answers.len())
                .enumerate()
                .for_each(|(guess_index, row)| {
                    let guess = words.guesses[guess_index];
                    for (answer_index, answer) in words.answers.iter().enumerate() {
                        row[answer_index] = feedback_code(guess, *answer);
                    }
                });
        });

        let temp_path = path.with_extension("bin.tmp");
        let file = File::create(&temp_path)
            .with_context(|| format!("failed to create {}", temp_path.display()))?;
        let mut writer = BufWriter::new(file);
        writer.write_all(MAGIC)?;
        writer.write_all(&FORMAT_VERSION.to_le_bytes())?;
        writer.write_all(&(words.guesses.len() as u32).to_le_bytes())?;
        writer.write_all(&(words.answers.len() as u32).to_le_bytes())?;
        writer.write_all(&hash_bytes(&words.guess_hash)?)?;
        writer.write_all(&hash_bytes(&words.answer_hash)?)?;
        writer.write_all(&data)?;
        writer.flush()?;
        writer.get_ref().sync_all()?;
        fs::rename(&temp_path, path)?;
        Ok(())
    }

    pub fn open(path: &Path, words: &WordLists) -> Result<Self> {
        let file = File::open(path)
            .with_context(|| format!("failed to open feedback matrix {}", path.display()))?;
        let mmap = unsafe { MmapOptions::new().map(&file)? };
        validate_header(&mmap, words)?;
        Ok(Self {
            bytes: MatrixBytes::Mapped(mmap),
            data_offset: HEADER_LEN,
            guess_count: words.guesses.len(),
            answer_count: words.answers.len(),
        })
    }

    pub fn owned(words: &WordLists) -> Self {
        let mut data = vec![0_u8; words.guesses.len() * words.answers.len()];
        for (guess_index, guess) in words.guesses.iter().enumerate() {
            for (answer_index, answer) in words.answers.iter().enumerate() {
                data[guess_index * words.answers.len() + answer_index] =
                    feedback_code(*guess, *answer);
            }
        }
        Self {
            bytes: MatrixBytes::Owned(data),
            data_offset: 0,
            guess_count: words.guesses.len(),
            answer_count: words.answers.len(),
        }
    }

    #[inline]
    pub fn get(&self, guess: u16, answer: u16) -> u8 {
        let index = self.data_offset + guess as usize * self.answer_count + answer as usize;
        match &self.bytes {
            MatrixBytes::Mapped(bytes) => bytes[index],
            MatrixBytes::Owned(bytes) => bytes[index],
        }
    }
}

fn hash_bytes(hash: &str) -> Result<[u8; 32]> {
    let decoded = hex::decode(hash)?;
    decoded
        .try_into()
        .map_err(|_| anyhow::anyhow!("expected a 32-byte SHA-256 hash"))
}

fn validate_header(bytes: &[u8], words: &WordLists) -> Result<()> {
    if bytes.len() < HEADER_LEN || &bytes[..8] != MAGIC {
        bail!("feedback matrix has an invalid header");
    }
    let version = u32::from_le_bytes(bytes[8..12].try_into().unwrap());
    let guesses = u32::from_le_bytes(bytes[12..16].try_into().unwrap()) as usize;
    let answers = u32::from_le_bytes(bytes[16..20].try_into().unwrap()) as usize;
    if version != FORMAT_VERSION {
        bail!("feedback matrix format {version} is unsupported");
    }
    if guesses != words.guesses.len() || answers != words.answers.len() {
        bail!("feedback matrix dimensions do not match the word lists");
    }
    if bytes[20..52] != hash_bytes(&words.guess_hash)?
        || bytes[52..84] != hash_bytes(&words.answer_hash)?
    {
        bail!("feedback matrix word-list hashes do not match");
    }
    let expected = HEADER_LEN + guesses * answers;
    if bytes.len() != expected {
        bail!(
            "feedback matrix has {} bytes; expected {expected}",
            bytes.len()
        );
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn duplicate_letters_match_wordle() {
        let guess = Word::parse("allee").unwrap();
        let answer = Word::parse("apple").unwrap();
        assert_eq!(pattern_text(feedback_code(guess, answer)), "GYBBG");
    }

    #[test]
    fn alternate_feedback_inputs_normalize() {
        assert_eq!(
            parse_pattern("BYGGB").unwrap(),
            parse_pattern("01220").unwrap()
        );
        assert_eq!(
            parse_pattern("⬛🟨🟩🟩⬜").unwrap(),
            parse_pattern("BYGGB").unwrap()
        );
        assert_eq!(parse_pattern("GGGGG").unwrap(), crate::ALL_GREEN);
        assert_eq!(crate::PATTERN_COUNT, 243);
    }
}
