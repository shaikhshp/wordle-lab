use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::Path;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Serialize, Deserialize)]
pub struct Word(pub [u8; 5]);

impl Word {
    pub fn parse(value: &str) -> Result<Self> {
        let normalized = value.trim().to_ascii_lowercase();
        if normalized.len() != 5 || !normalized.bytes().all(|byte| byte.is_ascii_lowercase()) {
            bail!("word must contain exactly five A-Z letters: {value:?}");
        }
        let mut letters = [0_u8; 5];
        for (index, byte) in normalized.bytes().enumerate() {
            letters[index] = byte - b'a';
        }
        Ok(Self(letters))
    }

    pub fn text(self) -> String {
        self.0
            .iter()
            .map(|letter| char::from(letter + b'a'))
            .collect()
    }
}

#[derive(Clone, Debug)]
pub struct WordLists {
    pub answers: Vec<Word>,
    pub guesses: Vec<Word>,
    pub answer_text: Vec<String>,
    pub guess_text: Vec<String>,
    pub answer_to_guess: Vec<u16>,
    pub guess_by_text: HashMap<String, u16>,
    pub answer_hash: String,
    pub guess_hash: String,
    pub lexical_guess_order: Vec<u16>,
}

impl WordLists {
    pub fn load(answer_path: &Path, guess_path: &Path) -> Result<Self> {
        let answer_bytes = fs::read(answer_path)
            .with_context(|| format!("failed to read {}", answer_path.display()))?;
        let guess_bytes = fs::read(guess_path)
            .with_context(|| format!("failed to read {}", guess_path.display()))?;
        let answers = parse_word_file(&answer_bytes, answer_path)?;
        let mut guesses = parse_word_file(&guess_bytes, guess_path)?;

        let mut seen: HashSet<Word> = guesses.iter().copied().collect();
        for answer in &answers {
            if seen.insert(*answer) {
                guesses.push(*answer);
            }
        }

        Self::from_words_with_hashes(
            answers,
            guesses,
            sha256_hex(&answer_bytes),
            sha256_hex(&guess_bytes),
        )
    }

    pub fn from_text(answers: &[&str], guesses: &[&str]) -> Result<Self> {
        let parsed_answers = answers
            .iter()
            .map(|word| Word::parse(word))
            .collect::<Result<Vec<_>>>()?;
        let mut parsed_guesses = guesses
            .iter()
            .map(|word| Word::parse(word))
            .collect::<Result<Vec<_>>>()?;
        let mut seen: HashSet<Word> = parsed_guesses.iter().copied().collect();
        for answer in &parsed_answers {
            if seen.insert(*answer) {
                parsed_guesses.push(*answer);
            }
        }
        let answer_payload = answers.join("\n") + "\n";
        let guess_payload = guesses.join("\n") + "\n";
        Self::from_words_with_hashes(
            parsed_answers,
            parsed_guesses,
            sha256_hex(answer_payload.as_bytes()),
            sha256_hex(guess_payload.as_bytes()),
        )
    }

    /// Build an independent answer universe from owned strings. This is used by
    /// live recovery without changing the hashes of the certified legacy lists.
    pub fn from_strings(answers: &[String], guesses: &[String]) -> Result<Self> {
        let answer_refs = answers.iter().map(String::as_str).collect::<Vec<_>>();
        let guess_refs = guesses.iter().map(String::as_str).collect::<Vec<_>>();
        Self::from_text(&answer_refs, &guess_refs)
    }

    fn from_words_with_hashes(
        answers: Vec<Word>,
        guesses: Vec<Word>,
        answer_hash: String,
        guess_hash: String,
    ) -> Result<Self> {
        if answers.is_empty() || answers.len() > u16::MAX as usize {
            bail!("answer list must contain between 1 and 65,535 words");
        }
        if guesses.is_empty() || guesses.len() > u16::MAX as usize {
            bail!("guess list must contain between 1 and 65,535 words");
        }

        let answer_text: Vec<String> = answers.iter().map(|word| word.text()).collect();
        let guess_text: Vec<String> = guesses.iter().map(|word| word.text()).collect();
        let guess_by_text: HashMap<String, u16> = guess_text
            .iter()
            .enumerate()
            .map(|(index, word)| (word.clone(), index as u16))
            .collect();

        let mut answer_to_guess = Vec::with_capacity(answers.len());
        for answer in &answer_text {
            let Some(index) = guess_by_text.get(answer) else {
                bail!("answer {answer:?} is missing from the accepted-guess list");
            };
            answer_to_guess.push(*index);
        }

        let mut lexical_guess_order: Vec<u16> = (0..guesses.len() as u16).collect();
        lexical_guess_order.sort_unstable_by(|left, right| {
            guess_text[*left as usize].cmp(&guess_text[*right as usize])
        });

        Ok(Self {
            answers,
            guesses,
            answer_text,
            guess_text,
            answer_to_guess,
            guess_by_text,
            answer_hash,
            guess_hash,
            lexical_guess_order,
        })
    }

    pub fn identity(&self, mode: &str, max_guesses: u8) -> String {
        format!(
            "wordle-optimal-v1|answers={}|guesses={}|mode={mode}|turns={max_guesses}",
            self.answer_hash, self.guess_hash
        )
    }
}

fn parse_word_file(bytes: &[u8], path: &Path) -> Result<Vec<Word>> {
    let text = std::str::from_utf8(bytes)
        .with_context(|| format!("{} is not valid UTF-8", path.display()))?;
    let mut words = Vec::new();
    let mut seen = HashSet::new();
    for (line_number, line) in text.lines().enumerate() {
        let value = line.trim();
        if value.is_empty() || value.starts_with('#') {
            continue;
        }
        let word = Word::parse(value)
            .with_context(|| format!("invalid word at {}:{}", path.display(), line_number + 1))?;
        if seen.insert(word) {
            words.push(word);
        }
    }
    if words.is_empty() {
        bail!("{} contains no valid words", path.display());
    }
    Ok(words)
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    hex::encode(Sha256::digest(bytes))
}
