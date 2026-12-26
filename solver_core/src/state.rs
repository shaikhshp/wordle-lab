use crate::feedback::pattern_digit;
use crate::words::{Word, WordLists};
use serde::{Deserialize, Serialize};
use std::fmt;
use std::hash::{Hash, Hasher};
use std::str::FromStr;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    Normal,
    Hard,
}

impl Mode {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Normal => "normal",
            Self::Hard => "hard",
        }
    }
}

impl fmt::Display for Mode {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(self.as_str())
    }
}

impl FromStr for Mode {
    type Err = String;

    fn from_str(value: &str) -> Result<Self, Self::Err> {
        match value.to_ascii_lowercase().as_str() {
            "normal" => Ok(Self::Normal),
            "hard" => Ok(Self::Hard),
            _ => Err(format!("unknown mode {value:?}; expected normal or hard")),
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq, Hash, Serialize, Deserialize)]
pub struct HardConstraint {
    /// 255 means unknown; other values are zero-based letters.
    pub greens: [u8; 5],
    pub minimum_counts: [u8; 26],
}

impl Default for HardConstraint {
    fn default() -> Self {
        Self {
            greens: [u8::MAX; 5],
            minimum_counts: [0; 26],
        }
    }
}

impl HardConstraint {
    pub fn is_legal(&self, word: Word) -> bool {
        for (position, required) in self.greens.iter().enumerate() {
            if *required != u8::MAX && word.0[position] != *required {
                return false;
            }
        }
        let mut counts = [0_u8; 26];
        for letter in word.0 {
            counts[letter as usize] += 1;
        }
        counts
            .iter()
            .zip(self.minimum_counts.iter())
            .all(|(actual, minimum)| actual >= minimum)
    }

    pub fn after_feedback(&self, guess: Word, pattern: u8) -> Self {
        let mut next = self.clone();
        let mut revealed_counts = [0_u8; 26];
        for position in 0..5 {
            let mark = pattern_digit(pattern, position);
            if mark == 2 {
                next.greens[position] = guess.0[position];
            }
            if mark == 1 || mark == 2 {
                revealed_counts[guess.0[position] as usize] += 1;
            }
        }
        for (minimum, revealed) in next.minimum_counts.iter_mut().zip(revealed_counts.iter()) {
            *minimum = (*minimum).max(*revealed);
        }
        next
    }
}

#[derive(Clone, Debug, Eq, Serialize, Deserialize)]
pub struct SearchState {
    pub answers: Vec<u16>,
    /// Canonical membership bitset for the remaining answers. The sorted IDs are
    /// retained as an iteration index, while this is the compact set
    /// representation used for equality and state-level set operations.
    pub answer_bits: Vec<u64>,
    pub turns_remaining: u8,
    pub hard_constraint: Option<HardConstraint>,
}

impl PartialEq for SearchState {
    fn eq(&self, other: &Self) -> bool {
        self.turns_remaining == other.turns_remaining
            && self.hard_constraint == other.hard_constraint
            && self.answer_bits == other.answer_bits
    }
}

impl Hash for SearchState {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.turns_remaining.hash(state);
        self.hard_constraint.hash(state);
        self.answer_bits.hash(state);
    }
}

impl SearchState {
    pub fn root(words: &WordLists, mode: Mode, max_guesses: u8) -> Self {
        Self::from_parts(
            (0..words.answers.len() as u16).collect(),
            max_guesses,
            (mode == Mode::Hard).then(HardConstraint::default),
        )
    }

    pub fn from_parts(
        answers: Vec<u16>,
        turns_remaining: u8,
        hard_constraint: Option<HardConstraint>,
    ) -> Self {
        debug_assert!(answers.windows(2).all(|pair| pair[0] < pair[1]));
        let answer_bits = answer_bitset(&answers);
        Self {
            answers,
            answer_bits,
            turns_remaining,
            hard_constraint,
        }
    }

    pub fn child(&self, answers: Vec<u16>, guess: Word, pattern: u8) -> Self {
        Self::from_parts(
            answers,
            self.turns_remaining.saturating_sub(1),
            self.hard_constraint
                .as_ref()
                .map(|constraint| constraint.after_feedback(guess, pattern)),
        )
    }

    pub fn is_guess_legal(&self, guess: Word) -> bool {
        self.hard_constraint
            .as_ref()
            .is_none_or(|constraint| constraint.is_legal(guess))
    }

    pub fn key(&self, mode: Mode) -> Vec<u8> {
        let constraint_bytes = if mode == Mode::Hard { 31 } else { 0 };
        let mut key = Vec::with_capacity(7 + constraint_bytes + self.answer_bits.len() * 8);
        key.push(2); // compact bitset key format version
        key.push(match mode {
            Mode::Normal => 0,
            Mode::Hard => 1,
        });
        key.push(self.turns_remaining);
        key.extend_from_slice(&(self.answers.len() as u16).to_le_bytes());
        key.extend_from_slice(&(self.answer_bits.len() as u16).to_le_bytes());
        if let Some(constraint) = &self.hard_constraint {
            key.extend_from_slice(&constraint.greens);
            key.extend_from_slice(&constraint.minimum_counts);
        }
        for word in &self.answer_bits {
            key.extend_from_slice(&word.to_le_bytes());
        }
        key
    }

    /// Key used by engine 1.0 checkpoints before states gained a compact bitset.
    /// Reads migrate these records lazily, so an interrupted older build remains
    /// fully reusable rather than requiring a fresh exact search.
    pub(crate) fn legacy_key(&self, mode: Mode) -> Vec<u8> {
        let constraint_bytes = if mode == Mode::Hard { 31 } else { 0 };
        let mut key = Vec::with_capacity(5 + constraint_bytes + self.answers.len() * 2);
        key.push(1);
        key.push(match mode {
            Mode::Normal => 0,
            Mode::Hard => 1,
        });
        key.push(self.turns_remaining);
        key.extend_from_slice(&(self.answers.len() as u16).to_le_bytes());
        if let Some(constraint) = &self.hard_constraint {
            key.extend_from_slice(&constraint.greens);
            key.extend_from_slice(&constraint.minimum_counts);
        }
        for answer in &self.answers {
            key.extend_from_slice(&answer.to_le_bytes());
        }
        key
    }
}

fn answer_bitset(answers: &[u16]) -> Vec<u64> {
    let Some(last) = answers.last() else {
        return Vec::new();
    };
    let mut bits = vec![0_u64; *last as usize / 64 + 1];
    for answer in answers {
        bits[*answer as usize / 64] |= 1_u64 << (*answer as usize % 64);
    }
    bits
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize, Deserialize)]
pub struct Solution {
    pub total_guesses: u32,
    pub worst_depth: u8,
    pub best_guess: u16,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ExactValue {
    Feasible(Solution),
    Infeasible,
}

impl ExactValue {
    pub fn solution(self) -> Option<Solution> {
        match self {
            Self::Feasible(solution) => Some(solution),
            Self::Infeasible => None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::feedback::parse_pattern;

    #[test]
    fn hard_mode_requires_green_positions_and_letter_multiplicity() {
        let start = HardConstraint::default();
        let guess = Word::parse("sassy").unwrap();
        let feedback = parse_pattern("YYGBB").unwrap();
        let constraint = start.after_feedback(guess, feedback);
        assert_eq!(constraint.greens[2], b's' - b'a');
        assert_eq!(constraint.minimum_counts[(b's' - b'a') as usize], 2);
        assert_eq!(constraint.minimum_counts[(b'a' - b'a') as usize], 1);
        assert!(constraint.is_legal(Word::parse("asset").unwrap()));
        assert!(!constraint.is_legal(Word::parse("aside").unwrap()));
    }

    #[test]
    fn hard_mode_allows_gray_reuse_and_yellow_in_same_position() {
        let start = HardConstraint::default();
        let guess = Word::parse("salet").unwrap();
        let feedback = parse_pattern("YBBBB").unwrap();
        let constraint = start.after_feedback(guess, feedback);
        assert!(constraint.is_legal(Word::parse("sissy").unwrap()));
        assert!(constraint.is_legal(Word::parse("sleet").unwrap()));
    }

    #[test]
    fn hard_mode_accumulates_greens_and_minimum_counts() {
        let first = HardConstraint::default().after_feedback(
            Word::parse("cigar").unwrap(),
            parse_pattern("GYBBB").unwrap(),
        );
        let second = first.after_feedback(
            Word::parse("caper").unwrap(),
            parse_pattern("GGBBB").unwrap(),
        );
        assert_eq!(second.greens[0], b'c' - b'a');
        assert_eq!(second.greens[1], b'a' - b'a');
        assert_eq!(second.minimum_counts[(b'c' - b'a') as usize], 1);
        assert_eq!(second.minimum_counts[(b'a' - b'a') as usize], 1);
        assert!(second.is_legal(Word::parse("cabin").unwrap()));
        assert!(!second.is_legal(Word::parse("cello").unwrap()));
    }

    #[test]
    fn answer_bitset_is_canonical() {
        let state = SearchState::from_parts(vec![0, 63, 64, 130], 3, None);
        assert_eq!(state.answer_bits, vec![1_u64 | (1_u64 << 63), 1, 4]);
        assert_eq!(
            state,
            SearchState::from_parts(vec![0, 63, 64, 130], 3, None)
        );
    }
}
