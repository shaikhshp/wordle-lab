use crate::cache::{PartialValue, PersistentMemo};
use crate::feedback::{FeedbackMatrix, pattern_text};
use crate::state::{ExactValue, Mode, SearchState, Solution};
use crate::words::WordLists;
use crate::{ALL_GREEN, INFINITY, PATTERN_COUNT};
use anyhow::{Result, bail};
use rayon::ThreadPool;
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use std::cmp::Ordering;
use std::collections::{BinaryHeap, HashMap, HashSet};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering as AtomicOrdering};
use std::time::{Duration, Instant};

#[derive(Clone, Debug)]
pub struct SearchConfig {
    pub mode: Mode,
    pub max_guesses: u8,
    pub jobs: usize,
}

#[derive(Clone, Copy, Debug, Serialize)]
pub struct HeuristicChoice {
    pub best_guess: u16,
    pub composite_score: f64,
    pub expected_candidates_after_guess: f64,
    pub worst_case_candidates_after_guess: usize,
    pub feedback_pattern_count: usize,
}

#[derive(Default, Clone, Debug, Serialize, Deserialize)]
pub struct SearchStats {
    pub states_started: u64,
    pub states_completed: u64,
    pub actions_seeded: u64,
    pub actions_refined: u64,
    pub actions_pruned: u64,
    pub equivalent_actions_removed: u64,
    pub non_splitting_actions_removed: u64,
    pub max_recursion_depth: u8,
}

#[derive(Clone)]
struct ActionSeed {
    guess: u16,
    lower_total: u32,
    lower_worst: u8,
    composite_score: u32,
    max_bucket: usize,
    sum_squares: u64,
    pattern_count: usize,
    is_answer_guess: bool,
    lexical_rank: usize,
    equivalence_signature: Option<Vec<u8>>,
}

/// The same explainable score used by the Python starter analyzer. It is only
/// an action-ordering hint: exact values and admissible bounds make every
/// pruning decision.
#[derive(Clone)]
struct CompositeOrderingModel {
    letter_presence: [u16; 26],
    position_frequency: [[u16; 26]; 5],
    best_five_presence_sum: u32,
    best_position_sum: u32,
}

impl CompositeOrderingModel {
    fn from_state(words: &WordLists, state: &SearchState) -> Self {
        let mut letter_presence = [0_u16; 26];
        let mut position_frequency = [[0_u16; 26]; 5];
        for answer in &state.answers {
            let word = words.answers[*answer as usize];
            let mut present = [false; 26];
            for (position, letter) in word.0.iter().enumerate() {
                present[*letter as usize] = true;
                position_frequency[position][*letter as usize] += 1;
            }
            for (letter, is_present) in present.into_iter().enumerate() {
                if is_present {
                    letter_presence[letter] += 1;
                }
            }
        }
        let mut sorted_presence = letter_presence;
        sorted_presence.sort_unstable_by(|left, right| right.cmp(left));
        let best_five_presence_sum = sorted_presence[..5].iter().map(|count| *count as u32).sum();
        let best_position_sum = position_frequency
            .iter()
            .map(|row| row.iter().copied().max().unwrap_or(0) as u32)
            .sum();
        Self {
            letter_presence,
            position_frequency,
            best_five_presence_sum,
            best_position_sum,
        }
    }

    fn score(
        &self,
        guess: crate::words::Word,
        counts: &[u16; PATTERN_COUNT],
        sum_squares: u64,
        max_bucket: usize,
        total: usize,
    ) -> u32 {
        let total_f = total as f64;
        let entropy = counts
            .iter()
            .filter(|count| **count > 0)
            .fold(0.0, |value, count| {
                let probability = *count as f64 / total_f;
                value - probability * probability.log2()
            });
        let max_entropy = (total.min(PATTERN_COUNT) as f64).log2().max(1.0);
        let entropy_quality = entropy / max_entropy;
        let expected_cut = 1.0 - sum_squares as f64 / (total_f * total_f);
        let worst_cut = 1.0 - max_bucket as f64 / total_f;

        let mut unique = [false; 26];
        let mut letter_sum = 0_u32;
        let mut position_sum = 0_u32;
        for (position, letter) in guess.0.iter().enumerate() {
            let letter = *letter as usize;
            position_sum += self.position_frequency[position][letter] as u32;
            if !unique[letter] {
                unique[letter] = true;
                letter_sum += self.letter_presence[letter] as u32;
            }
        }
        let unique_count = unique.iter().filter(|present| **present).count();
        let letter_quality = if self.best_five_presence_sum == 0 {
            0.0
        } else {
            letter_sum as f64 / self.best_five_presence_sum as f64
        };
        let position_quality = if self.best_position_sum == 0 {
            0.0
        } else {
            position_sum as f64 / self.best_position_sum as f64
        };
        let weighted = 0.35 * entropy_quality.clamp(0.0, 1.0)
            + 0.35 * expected_cut.clamp(0.0, 1.0)
            + 0.15 * worst_cut.clamp(0.0, 1.0)
            + 0.08 * letter_quality.clamp(0.0, 1.0)
            + 0.05 * position_quality.clamp(0.0, 1.0)
            + 0.02 * (unique_count as f64 / 5.0);
        (weighted * 100_000_000.0).round() as u32
    }
}

#[derive(Clone)]
struct ChildProgress {
    state: SearchState,
    lower_total: u32,
    lower_worst: u8,
    normal_bound_checked: bool,
    strengthened: bool,
    exact: Option<ExactValue>,
}

struct ActionProgress {
    seed: ActionSeed,
    children: Vec<ChildProgress>,
    infeasible: bool,
}

impl ActionProgress {
    fn lower_total(&self, immediate_cost: u32) -> u32 {
        if self.infeasible {
            return INFINITY;
        }
        self.children.iter().fold(immediate_cost, |total, child| {
            total.saturating_add(match child.exact {
                Some(ExactValue::Feasible(solution)) => solution.total_guesses,
                Some(ExactValue::Infeasible) => INFINITY,
                None => child.lower_total,
            })
        })
    }

    fn lower_worst(&self) -> u8 {
        if self.children.is_empty() {
            return 1;
        }
        1 + self
            .children
            .iter()
            .map(|child| match child.exact {
                Some(ExactValue::Feasible(solution)) => solution.worst_depth,
                Some(ExactValue::Infeasible) => u8::MAX / 2,
                None => child.lower_worst,
            })
            .max()
            .unwrap_or(0)
    }

    fn unresolved_child(&self) -> Option<usize> {
        let select = |stage: u8| {
            self.children
                .iter()
                .enumerate()
                .filter(|(_, child)| {
                    child.exact.is_none()
                        && match stage {
                            0 => !child.normal_bound_checked,
                            1 => {
                                child.normal_bound_checked
                                    && !child.strengthened
                                    && child.state.turns_remaining > 2
                            }
                            _ => true,
                        }
                })
                .max_by_key(|(_, child)| (child.lower_total, child.state.answers.len()))
                .map(|(index, _)| index)
        };
        select(0).or_else(|| select(1)).or_else(|| select(2))
    }

    fn exact_solution(&self, immediate_cost: u32) -> Option<ExactValue> {
        if self.infeasible {
            return Some(ExactValue::Infeasible);
        }
        if self.children.iter().any(|child| child.exact.is_none()) {
            return None;
        }
        let mut total = immediate_cost;
        let mut worst = 1_u8;
        for child in &self.children {
            let ExactValue::Feasible(solution) = child.exact.unwrap() else {
                return Some(ExactValue::Infeasible);
            };
            total = total.saturating_add(solution.total_guesses);
            worst = worst.max(1 + solution.worst_depth);
        }
        Some(ExactValue::Feasible(Solution {
            total_guesses: total,
            worst_depth: worst,
            best_guess: self.seed.guess,
        }))
    }
}

#[derive(Clone, Eq, PartialEq)]
struct QueueEntry {
    lower_total: u32,
    lower_worst: u8,
    composite_score: u32,
    lexical_rank: usize,
    guess: u16,
}

impl Ord for QueueEntry {
    fn cmp(&self, other: &Self) -> Ordering {
        // BinaryHeap is a max-heap; reverse the desired ascending priority.
        other
            .lower_total
            .cmp(&self.lower_total)
            .then_with(|| other.lower_worst.cmp(&self.lower_worst))
            .then_with(|| self.composite_score.cmp(&other.composite_score))
            .then_with(|| other.lexical_rank.cmp(&self.lexical_rank))
            .then_with(|| other.guess.cmp(&self.guess))
    }
}

impl PartialOrd for QueueEntry {
    fn partial_cmp(&self, other: &Self) -> Option<Ordering> {
        Some(self.cmp(other))
    }
}

pub struct SearchEngine<'a> {
    pub words: &'a WordLists,
    pub matrix: &'a FeedbackMatrix,
    pub memo: PersistentMemo,
    pub config: SearchConfig,
    pool: ThreadPool,
    lexical_rank: Vec<usize>,
    interrupted: Arc<AtomicBool>,
    one_step_bounds: HashMap<Vec<u8>, Option<(u32, u8)>>,
    normal_lower_memo: Option<PersistentMemo>,
    pub stats: SearchStats,
    root_answer_count: usize,
    last_progress: Instant,
    started_at: Instant,
}

impl<'a> SearchEngine<'a> {
    pub fn new(
        words: &'a WordLists,
        matrix: &'a FeedbackMatrix,
        memo: PersistentMemo,
        config: SearchConfig,
        interrupted: Arc<AtomicBool>,
    ) -> Result<Self> {
        let pool = rayon::ThreadPoolBuilder::new()
            .num_threads(config.jobs.max(1))
            .build()?;
        let mut lexical_rank = vec![0; words.guesses.len()];
        for (rank, guess) in words.lexical_guess_order.iter().enumerate() {
            lexical_rank[*guess as usize] = rank;
        }
        Ok(Self {
            words,
            matrix,
            memo,
            config,
            pool,
            lexical_rank,
            interrupted,
            one_step_bounds: HashMap::new(),
            normal_lower_memo: None,
            stats: SearchStats::default(),
            root_answer_count: words.answers.len(),
            last_progress: Instant::now(),
            started_at: Instant::now(),
        })
    }

    pub fn solve_root(&mut self) -> Result<ExactValue> {
        let root = SearchState::root(self.words, self.config.mode, self.config.max_guesses);
        self.solve_state(&root, 0)
    }

    pub fn attach_normal_lower_bound_cache(&mut self, memo: PersistentMemo) {
        self.normal_lower_memo = Some(memo);
    }

    pub fn solve_state_public(&mut self, state: &SearchState) -> Result<ExactValue> {
        self.solve_state(state, 0)
    }

    /// Select a deterministic one-step move without claiming recursive
    /// optimality. Exact feedback partitions dominate this ordering score.
    pub fn heuristic_choice(&mut self, state: &SearchState) -> Result<Option<HeuristicChoice>> {
        if state.answers.len() == 1 {
            let answer = state.answers[0] as usize;
            return Ok(Some(HeuristicChoice {
                best_guess: self.words.answer_to_guess[answer],
                composite_score: 100.0,
                expected_candidates_after_guess: 0.0,
                worst_case_candidates_after_guess: 0,
                feedback_pattern_count: 1,
            }));
        }
        let seeds = self.build_action_seeds(state)?;
        let best = seeds.into_iter().max_by(|left, right| {
            left.composite_score
                .cmp(&right.composite_score)
                .then_with(|| right.max_bucket.cmp(&left.max_bucket))
                .then_with(|| right.sum_squares.cmp(&left.sum_squares))
                .then_with(|| left.is_answer_guess.cmp(&right.is_answer_guess))
                .then_with(|| right.lexical_rank.cmp(&left.lexical_rank))
        });
        Ok(best.map(|seed| HeuristicChoice {
            best_guess: seed.guess,
            composite_score: seed.composite_score as f64 / 1_000_000.0,
            expected_candidates_after_guess: seed.sum_squares as f64 / state.answers.len() as f64,
            worst_case_candidates_after_guess: seed.max_bucket,
            feedback_pattern_count: seed.pattern_count,
        }))
    }

    pub fn audit_state(&mut self, state: &SearchState) -> Result<ExactValue> {
        self.solve_uncached(state, 0)
    }

    /// Return the admissible lower bound used before recursively exactifying a
    /// state. This is exposed so verification tests and diagnostics can compare
    /// the pruning bound with independently enumerated optima.
    pub fn admissible_lower_bound(&mut self, state: &SearchState) -> Result<Option<(u32, u8)>> {
        self.one_step_bound(state)
    }

    fn solve_state(&mut self, state: &SearchState, depth: u8) -> Result<ExactValue> {
        self.check_interrupted()?;
        if let Some(value) = self.cached_value(state)? {
            return Ok(value);
        }
        self.solve_uncached(state, depth)
    }

    pub fn cached_value(&mut self, state: &SearchState) -> Result<Option<ExactValue>> {
        let key = state.key(self.config.mode);
        if let Some(value) = self.memo.get(&key)? {
            return Ok(Some(value));
        }
        let legacy_key = state.legacy_key(self.config.mode);
        if let Some(value) = self.memo.get(&legacy_key)? {
            self.memo.put(key, value)?;
            return Ok(Some(value));
        }
        Ok(None)
    }

    fn cached_partial(&self, state: &SearchState) -> Result<Option<PartialValue>> {
        let key = state.key(self.config.mode);
        if let Some(value) = self.memo.get_partial(&key)? {
            return Ok(Some(value));
        }
        if let Some(value) = self.memo.get_partial(&state.legacy_key(self.config.mode))? {
            self.memo.put_partial(&key, value)?;
            return Ok(Some(value));
        }
        Ok(None)
    }

    fn solve_uncached(&mut self, state: &SearchState, depth: u8) -> Result<ExactValue> {
        self.check_interrupted()?;
        self.stats.states_started += 1;
        self.stats.max_recursion_depth = self.stats.max_recursion_depth.max(depth);
        let key = state.key(self.config.mode);
        let answer_count = state.answers.len();

        if answer_count == 0 {
            let result = ExactValue::Infeasible;
            self.finish_state(key, result)?;
            return Ok(result);
        }
        if state.turns_remaining == 0
            || generic_lower_bound(answer_count, state.turns_remaining).is_none()
        {
            let result = ExactValue::Infeasible;
            self.finish_state(key, result)?;
            return Ok(result);
        }
        if answer_count == 1 {
            let answer = state.answers[0] as usize;
            let guess = self.words.answer_to_guess[answer];
            if !state.is_guess_legal(self.words.guesses[guess as usize]) {
                let result = ExactValue::Infeasible;
                self.finish_state(key, result)?;
                return Ok(result);
            }
            let result = ExactValue::Feasible(Solution {
                total_guesses: 1,
                worst_depth: 1,
                best_guess: guess,
            });
            self.finish_state(key, result)?;
            return Ok(result);
        }
        if state.turns_remaining == 1 {
            let result = ExactValue::Infeasible;
            self.finish_state(key, result)?;
            return Ok(result);
        }

        let seeds = self.build_action_seeds(state)?;
        if seeds.is_empty() {
            let result = ExactValue::Infeasible;
            self.finish_state(key, result)?;
            return Ok(result);
        }
        if state.turns_remaining == 2 {
            let result = self.solve_two_turns(state, &seeds);
            self.finish_state(key, result)?;
            return Ok(result);
        }

        let partial = self.cached_partial(state)?;
        // A cached state lower bound applies to every action: if
        // min_g V(state, g) >= L, then V(state, g) >= L for each g.  Carrying
        // that floor into the action queue avoids replaying thousands of
        // already-certified refinements after an interrupted build.
        let cached_state_floor = partial.map_or(0, |value| value.lower_bound);
        let mut incumbent = partial.and_then(|value| {
            Some(Solution {
                total_guesses: value.upper_bound?,
                worst_depth: value.upper_worst?,
                best_guess: value.best_guess?,
            })
        });
        let mut initial_order: Vec<&ActionSeed> = seeds.iter().collect();
        initial_order.sort_unstable_by(|left, right| {
            let left_partial = partial.and_then(|value| value.best_guess) == Some(left.guess);
            let right_partial = partial.and_then(|value| value.best_guess) == Some(right.guess);
            right_partial
                .cmp(&left_partial)
                .then_with(|| right.is_answer_guess.cmp(&left.is_answer_guess))
                .then_with(|| right.composite_score.cmp(&left.composite_score))
                .then_with(|| left.max_bucket.cmp(&right.max_bucket))
                .then_with(|| left.sum_squares.cmp(&right.sum_squares))
                .then_with(|| right.pattern_count.cmp(&left.pattern_count))
                .then_with(|| left.lexical_rank.cmp(&right.lexical_rank))
        });

        let immediate_cost = answer_count as u32;
        let mut initial_guess = None;
        if incumbent.is_none() {
            for seed in initial_order {
                let mut progress = self.make_progress(state, seed.clone())?;
                while progress.exact_solution(immediate_cost).is_none() {
                    self.refine_action(&mut progress, depth)?;
                }
                if let Some(ExactValue::Feasible(solution)) =
                    progress.exact_solution(immediate_cost)
                {
                    incumbent = Some(solution);
                    initial_guess = Some(seed.guess);
                    break;
                }
            }
        }

        let mut queue = BinaryHeap::new();
        for seed in &seeds {
            if Some(seed.guess) == initial_guess {
                continue;
            }
            if incumbent.is_none_or(|best| self.seed_could_beat(seed, best)) {
                queue.push(QueueEntry {
                    lower_total: seed.lower_total.max(cached_state_floor),
                    lower_worst: seed.lower_worst,
                    composite_score: seed.composite_score,
                    lexical_rank: seed.lexical_rank,
                    guess: seed.guess,
                });
            } else {
                self.stats.actions_pruned += 1;
            }
        }
        let seed_by_guess: HashMap<u16, ActionSeed> =
            seeds.into_iter().map(|seed| (seed.guess, seed)).collect();
        let mut progresses: HashMap<u16, ActionProgress> = HashMap::new();
        let mut iterations = 0_u64;

        while let Some(entry) = queue.pop() {
            self.check_interrupted()?;
            if let Some(best) = incumbent
                && !self.bound_could_beat(entry.lower_total, entry.lower_worst, entry.guess, best)
            {
                self.stats.actions_pruned += 1 + queue.len() as u64;
                break;
            }

            let mut progress = match progresses.remove(&entry.guess) {
                Some(progress) => progress,
                None => self.make_progress(state, seed_by_guess[&entry.guess].clone())?,
            };
            self.refine_action(&mut progress, depth)?;
            iterations += 1;

            match progress.exact_solution(immediate_cost) {
                Some(ExactValue::Feasible(candidate)) => {
                    if incumbent.is_none_or(|best| self.solution_better(candidate, best)) {
                        incumbent = Some(candidate);
                    }
                }
                Some(ExactValue::Infeasible) => {}
                None => {
                    let lower_total = progress.lower_total(immediate_cost).max(cached_state_floor);
                    let lower_worst = progress.lower_worst();
                    if incumbent.is_none_or(|best| {
                        self.bound_could_beat(lower_total, lower_worst, progress.seed.guess, best)
                    }) {
                        queue.push(QueueEntry {
                            lower_total,
                            lower_worst,
                            composite_score: progress.seed.composite_score,
                            lexical_rank: progress.seed.lexical_rank,
                            guess: progress.seed.guess,
                        });
                        progresses.insert(progress.seed.guess, progress);
                    } else {
                        self.stats.actions_pruned += 1;
                    }
                }
            }

            if iterations.is_multiple_of(32) && answer_count >= 100 {
                let lower = queue.peek().map_or_else(
                    || incumbent.map_or(INFINITY, |value| value.total_guesses),
                    |entry| entry.lower_total,
                );
                self.memo.put_partial(
                    &key,
                    PartialValue {
                        lower_bound: lower,
                        upper_bound: incumbent.map(|value| value.total_guesses),
                        upper_worst: incumbent.map(|value| value.worst_depth),
                        best_guess: incumbent.map(|value| value.best_guess),
                    },
                )?;
                self.maybe_report(state, lower, incumbent)?;
            }
        }

        let result = incumbent.map_or(ExactValue::Infeasible, ExactValue::Feasible);
        self.finish_state(key, result)?;
        Ok(result)
    }

    fn solve_two_turns(&self, _state: &SearchState, seeds: &[ActionSeed]) -> ExactValue {
        seeds
            .iter()
            .map(|seed| Solution {
                total_guesses: seed.lower_total,
                worst_depth: seed.lower_worst,
                best_guess: seed.guess,
            })
            .min_by(|left, right| self.compare_solutions(*left, *right))
            .map_or(ExactValue::Infeasible, ExactValue::Feasible)
    }

    fn build_action_seeds(&mut self, state: &SearchState) -> Result<Vec<ActionSeed>> {
        let words = self.words;
        let matrix = self.matrix;
        let mode = self.config.mode;
        let lexical_rank = &self.lexical_rank;
        let ordering_model = CompositeOrderingModel::from_state(words, state);
        let compute = || {
            words
                .lexical_guess_order
                .par_iter()
                .filter_map(|guess| {
                    summarize_action(
                        words,
                        matrix,
                        mode,
                        state,
                        *guess,
                        lexical_rank[*guess as usize],
                        &ordering_model,
                    )
                })
                .collect::<Vec<_>>()
        };
        let mut seeds = if state.answers.len() >= 64 && self.config.jobs > 1 {
            self.pool.install(compute)
        } else {
            words
                .lexical_guess_order
                .iter()
                .filter_map(|guess| {
                    summarize_action(
                        words,
                        matrix,
                        mode,
                        state,
                        *guess,
                        lexical_rank[*guess as usize],
                        &ordering_model,
                    )
                })
                .collect()
        };

        let legal_action_count = words
            .guesses
            .iter()
            .filter(|guess| state.is_guess_legal(**guess))
            .count();
        self.stats.non_splitting_actions_removed +=
            legal_action_count.saturating_sub(seeds.len()) as u64;
        let before = seeds.len();
        let mut signatures = HashSet::new();
        seeds.retain(|seed| {
            seed.equivalence_signature
                .as_ref()
                .is_none_or(|signature| signatures.insert(signature.clone()))
        });
        self.stats.equivalent_actions_removed += (before - seeds.len()) as u64;
        self.stats.actions_seeded += seeds.len() as u64;
        Ok(seeds)
    }

    fn make_progress(&self, state: &SearchState, seed: ActionSeed) -> Result<ActionProgress> {
        let guess_word = self.words.guesses[seed.guess as usize];
        let mut buckets: [Vec<u16>; PATTERN_COUNT] = std::array::from_fn(|_| Vec::new());
        for answer in &state.answers {
            let pattern = self.matrix.get(seed.guess, *answer);
            if pattern != ALL_GREEN {
                buckets[pattern as usize].push(*answer);
            }
        }
        let mut children = Vec::new();
        for (pattern, answers) in buckets.into_iter().enumerate() {
            if answers.is_empty() {
                continue;
            }
            let child = state.child(answers, guess_word, pattern as u8);
            let Some(lower_total) = generic_lower_bound(child.answers.len(), child.turns_remaining)
            else {
                return Ok(ActionProgress {
                    seed,
                    children: Vec::new(),
                    infeasible: true,
                });
            };
            let lower_worst = generic_worst_depth(child.answers.len(), child.turns_remaining)
                .expect("finite generic total has finite depth");
            children.push(ChildProgress {
                state: child,
                lower_total,
                lower_worst,
                normal_bound_checked: self.config.mode == Mode::Normal,
                strengthened: false,
                exact: None,
            });
        }
        children.sort_unstable_by(|left, right| {
            right
                .lower_total
                .cmp(&left.lower_total)
                .then_with(|| right.state.answers.len().cmp(&left.state.answers.len()))
        });
        Ok(ActionProgress {
            seed,
            children,
            infeasible: false,
        })
    }

    fn refine_action(&mut self, progress: &mut ActionProgress, depth: u8) -> Result<()> {
        if progress.infeasible {
            return Ok(());
        }
        let Some(index) = progress.unresolved_child() else {
            return Ok(());
        };
        let child_state = progress.children[index].state.clone();
        if let Some(value) = self.cached_value(&child_state)? {
            progress.children[index].exact = Some(value);
            if value == ExactValue::Infeasible {
                progress.infeasible = true;
            }
        } else if !progress.children[index].normal_bound_checked {
            progress.children[index].normal_bound_checked = true;
            if let Some(value) = self.normal_lower_bound(&child_state)? {
                match value {
                    ExactValue::Feasible(solution) => {
                        progress.children[index].lower_total = progress.children[index]
                            .lower_total
                            .max(solution.total_guesses);
                        progress.children[index].lower_worst = progress.children[index]
                            .lower_worst
                            .max(solution.worst_depth);
                    }
                    ExactValue::Infeasible => {
                        progress.children[index].exact = Some(ExactValue::Infeasible);
                        progress.infeasible = true;
                    }
                }
            }
        } else if !progress.children[index].strengthened && child_state.turns_remaining > 2 {
            match self.one_step_bound(&child_state)? {
                Some((lower_total, lower_worst)) => {
                    progress.children[index].lower_total = lower_total;
                    progress.children[index].lower_worst = lower_worst;
                    progress.children[index].strengthened = true;
                }
                None => {
                    progress.children[index].exact = Some(ExactValue::Infeasible);
                    progress.infeasible = true;
                }
            }
        } else {
            let value = self.solve_state(&child_state, depth + 1)?;
            progress.children[index].exact = Some(value);
            if value == ExactValue::Infeasible {
                progress.infeasible = true;
            }
        }
        self.stats.actions_refined += 1;
        Ok(())
    }

    fn normal_lower_bound(&mut self, state: &SearchState) -> Result<Option<ExactValue>> {
        let Some(memo) = self.normal_lower_memo.as_mut() else {
            return Ok(None);
        };
        let normal_state =
            SearchState::from_parts(state.answers.clone(), state.turns_remaining, None);
        if let Some(value) = memo.get(&normal_state.key(Mode::Normal))? {
            return Ok(Some(value));
        }
        memo.get(&normal_state.legacy_key(Mode::Normal))
    }

    fn one_step_bound(&mut self, state: &SearchState) -> Result<Option<(u32, u8)>> {
        let key = state.key(self.config.mode);
        if let Some(bound) = self.one_step_bounds.get(&key) {
            return Ok(*bound);
        }
        let generic = generic_lower_bound(state.answers.len(), state.turns_remaining).zip(
            generic_worst_depth(state.answers.len(), state.turns_remaining),
        );
        let result = if state.answers.len() <= 1 {
            generic
        } else if state.turns_remaining <= 1 {
            None
        } else {
            let seeds = self.build_action_seeds(state)?;
            if seeds.is_empty() {
                None
            } else {
                let minimum_total = seeds.iter().map(|seed| seed.lower_total).min().unwrap();
                let minimum_worst = seeds.iter().map(|seed| seed.lower_worst).min().unwrap();
                Some((minimum_total, minimum_worst))
            }
        };
        if self.one_step_bounds.len() >= 500_000 {
            self.one_step_bounds.clear();
        }
        self.one_step_bounds.insert(key, result);
        Ok(result)
    }

    pub fn children_for_guess(&self, state: &SearchState, guess: u16) -> Vec<(u8, SearchState)> {
        let guess_word = self.words.guesses[guess as usize];
        let mut buckets: [Vec<u16>; PATTERN_COUNT] = std::array::from_fn(|_| Vec::new());
        for answer in &state.answers {
            let pattern = self.matrix.get(guess, *answer);
            if pattern != ALL_GREEN {
                buckets[pattern as usize].push(*answer);
            }
        }
        buckets
            .into_iter()
            .enumerate()
            .filter(|(_, answers)| !answers.is_empty())
            .map(|(pattern, answers)| {
                (
                    pattern as u8,
                    state.child(answers, guess_word, pattern as u8),
                )
            })
            .collect()
    }

    fn seed_could_beat(&self, seed: &ActionSeed, incumbent: Solution) -> bool {
        self.bound_could_beat(seed.lower_total, seed.lower_worst, seed.guess, incumbent)
    }

    fn bound_could_beat(&self, total: u32, worst: u8, guess: u16, incumbent: Solution) -> bool {
        total < incumbent.total_guesses
            || total == incumbent.total_guesses
                && (worst < incumbent.worst_depth
                    || worst == incumbent.worst_depth
                        && self.words.guess_text[guess as usize]
                            < self.words.guess_text[incumbent.best_guess as usize])
    }

    fn solution_better(&self, candidate: Solution, incumbent: Solution) -> bool {
        self.compare_solutions(candidate, incumbent) == Ordering::Less
    }

    fn compare_solutions(&self, left: Solution, right: Solution) -> Ordering {
        left.total_guesses
            .cmp(&right.total_guesses)
            .then_with(|| left.worst_depth.cmp(&right.worst_depth))
            .then_with(|| {
                self.words.guess_text[left.best_guess as usize]
                    .cmp(&self.words.guess_text[right.best_guess as usize])
            })
    }

    fn finish_state(&mut self, key: Vec<u8>, value: ExactValue) -> Result<()> {
        self.memo.put(key.clone(), value)?;
        self.memo.delete_partial(&key)?;
        self.stats.states_completed += 1;
        Ok(())
    }

    fn check_interrupted(&mut self) -> Result<()> {
        if self.interrupted.load(AtomicOrdering::Relaxed) {
            self.memo.flush()?;
            bail!("search interrupted; completed subproblems were checkpointed");
        }
        Ok(())
    }

    fn maybe_report(
        &mut self,
        state: &SearchState,
        lower: u32,
        incumbent: Option<Solution>,
    ) -> Result<()> {
        if self.last_progress.elapsed() < Duration::from_secs(30) {
            return Ok(());
        }
        self.memo.flush()?;
        let upper = incumbent
            .map(|value| value.total_guesses.to_string())
            .unwrap_or_else(|| "none".to_string());
        let guess = incumbent
            .map(|value| self.words.guess_text[value.best_guess as usize].clone())
            .unwrap_or_else(|| "none".to_string());
        eprintln!(
            "search mode={} candidates={} turns={} lower={} upper={} best={} states={} elapsed={}s",
            self.config.mode,
            state.answers.len(),
            state.turns_remaining,
            lower,
            upper,
            guess,
            self.stats.states_completed,
            self.started_at.elapsed().as_secs()
        );
        self.last_progress = Instant::now();
        Ok(())
    }

    pub fn elapsed(&self) -> Duration {
        self.started_at.elapsed()
    }

    pub fn root_answer_count(&self) -> usize {
        self.root_answer_count
    }
}

/// Score a state without opening a search cache. This is used for an immediate
/// live fallback over a compact, history-filtered answer universe.
pub fn heuristic_choice_for_state(
    words: &WordLists,
    matrix: &FeedbackMatrix,
    mode: Mode,
    state: &SearchState,
) -> Option<HeuristicChoice> {
    if state.answers.len() == 1 {
        let answer = state.answers[0] as usize;
        return Some(HeuristicChoice {
            best_guess: words.answer_to_guess[answer],
            composite_score: 100.0,
            expected_candidates_after_guess: 0.0,
            worst_case_candidates_after_guess: 0,
            feedback_pattern_count: 1,
        });
    }
    let ordering_model = CompositeOrderingModel::from_state(words, state);
    let mut lexical_rank = vec![0; words.guesses.len()];
    for (rank, guess) in words.lexical_guess_order.iter().enumerate() {
        lexical_rank[*guess as usize] = rank;
    }
    let best = words
        .lexical_guess_order
        .iter()
        .filter_map(|guess| {
            summarize_action(
                words,
                matrix,
                mode,
                state,
                *guess,
                lexical_rank[*guess as usize],
                &ordering_model,
            )
        })
        .max_by(|left, right| {
            left.composite_score
                .cmp(&right.composite_score)
                .then_with(|| right.max_bucket.cmp(&left.max_bucket))
                .then_with(|| right.sum_squares.cmp(&left.sum_squares))
                .then_with(|| left.is_answer_guess.cmp(&right.is_answer_guess))
                .then_with(|| right.lexical_rank.cmp(&left.lexical_rank))
        })?;
    Some(HeuristicChoice {
        best_guess: best.guess,
        composite_score: best.composite_score as f64 / 1_000_000.0,
        expected_candidates_after_guess: best.sum_squares as f64 / state.answers.len() as f64,
        worst_case_candidates_after_guess: best.max_bucket,
        feedback_pattern_count: best.pattern_count,
    })
}

fn summarize_action(
    words: &WordLists,
    matrix: &FeedbackMatrix,
    mode: Mode,
    state: &SearchState,
    guess: u16,
    lexical_rank: usize,
    ordering_model: &CompositeOrderingModel,
) -> Option<ActionSeed> {
    let guess_word = words.guesses[guess as usize];
    if !state.is_guess_legal(guess_word) {
        return None;
    }
    let mut counts = [0_u16; PATTERN_COUNT];
    let mut signature = Vec::with_capacity(state.answers.len() + PATTERN_COUNT * 31);
    let mut hard_class_constraints = Vec::<[u8; 31]>::new();
    let mut classes = [u8::MAX; PATTERN_COUNT];
    let mut next_class = 0_u8;
    let mut is_answer_guess = false;

    for answer in &state.answers {
        let pattern = matrix.get(guess, *answer);
        counts[pattern as usize] += 1;
        if pattern == ALL_GREEN {
            is_answer_guess = true;
        }
        if pattern == ALL_GREEN {
            signature.push(254);
        } else {
            let class = &mut classes[pattern as usize];
            if *class == u8::MAX {
                *class = next_class;
                next_class += 1;
                if mode == Mode::Hard {
                    let constraint = state
                        .hard_constraint
                        .as_ref()
                        .expect("hard states carry a constraint")
                        .after_feedback(guess_word, pattern);
                    let mut bytes = [0_u8; 31];
                    bytes[..5].copy_from_slice(&constraint.greens);
                    bytes[5..].copy_from_slice(&constraint.minimum_counts);
                    hard_class_constraints.push(bytes);
                }
            }
            signature.push(*class);
        }
    }
    for constraint in hard_class_constraints {
        signature.extend_from_slice(&constraint);
    }

    let non_green: Vec<usize> = counts
        .iter()
        .enumerate()
        .filter(|(pattern, count)| *pattern != ALL_GREEN as usize && **count > 0)
        .map(|(_, count)| *count as usize)
        .collect();
    if non_green.len() == 1 && non_green[0] == state.answers.len() {
        return None;
    }

    let mut lower_total = state.answers.len() as u32;
    let mut lower_worst = 1_u8;
    let mut max_bucket = 0_usize;
    let mut sum_squares = 0_u64;
    for size in &non_green {
        let child_turns = state.turns_remaining.saturating_sub(1);
        let child_lower = generic_lower_bound(*size, child_turns)?;
        let child_worst = generic_worst_depth(*size, child_turns)?;
        lower_total = lower_total.checked_add(child_lower)?;
        lower_worst = lower_worst.max(1 + child_worst);
        max_bucket = max_bucket.max(*size);
        sum_squares += (*size as u64) * (*size as u64);
    }
    let pattern_count = counts.iter().filter(|count| **count > 0).count();
    let composite_score = ordering_model.score(
        guess_word,
        &counts,
        sum_squares,
        max_bucket,
        state.answers.len(),
    );

    Some(ActionSeed {
        guess,
        lower_total,
        lower_worst,
        composite_score,
        max_bucket,
        sum_squares,
        pattern_count,
        is_answer_guess,
        lexical_rank,
        equivalence_signature: Some(signature),
    })
}

pub fn generic_lower_bound(answer_count: usize, turns_remaining: u8) -> Option<u32> {
    if answer_count == 0 {
        return Some(0);
    }
    let mut remaining = answer_count as u128;
    let mut level_capacity = 1_u128;
    let mut total = 0_u128;
    for depth in 1..=turns_remaining as u128 {
        let at_depth = remaining.min(level_capacity);
        total += at_depth * depth;
        remaining -= at_depth;
        if remaining == 0 {
            return (total <= u32::MAX as u128).then_some(total as u32);
        }
        level_capacity = level_capacity.saturating_mul(242);
    }
    None
}

pub fn generic_worst_depth(answer_count: usize, turns_remaining: u8) -> Option<u8> {
    if answer_count == 0 {
        return Some(0);
    }
    let mut covered = 0_u128;
    let mut level_capacity = 1_u128;
    for depth in 1..=turns_remaining {
        covered += level_capacity;
        if covered >= answer_count as u128 {
            return Some(depth);
        }
        level_capacity = level_capacity.saturating_mul(242);
    }
    None
}

pub fn describe_solution(words: &WordLists, state: &SearchState, solution: Solution) -> String {
    format!(
        "{} total={} average={:.6} worst={} candidates={}",
        words.guess_text[solution.best_guess as usize].to_ascii_uppercase(),
        solution.total_guesses,
        solution.total_guesses as f64 / state.answers.len() as f64,
        solution.worst_depth,
        state.answers.len()
    )
}

pub fn describe_pattern(pattern: u8) -> String {
    pattern_text(pattern)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cache::PersistentMemo;
    use crate::feedback::FeedbackMatrix;
    use crate::words::WordLists;
    use std::sync::atomic::AtomicBool;
    use tempfile::tempdir;

    #[test]
    fn generic_bounds_are_admissible_capacities() {
        assert_eq!(generic_lower_bound(1, 1), Some(1));
        assert_eq!(generic_lower_bound(2, 1), None);
        assert_eq!(generic_lower_bound(2, 2), Some(3));
        assert_eq!(generic_lower_bound(243, 2), Some(485));
        assert_eq!(generic_lower_bound(244, 2), None);
        assert_eq!(generic_worst_depth(243, 2), Some(2));
    }

    #[test]
    fn tiny_dictionary_solves_exactly() {
        let words = WordLists::from_text(
            &["cigar", "rebut", "sissy", "humph"],
            &["cigar", "rebut", "sissy", "humph", "crane"],
        )
        .unwrap();
        let matrix = FeedbackMatrix::owned(&words);
        let directory = tempdir().unwrap();
        let memo = PersistentMemo::open(
            &directory.path().join("tiny.redb"),
            &words.identity("normal", 6),
            16 * 1024 * 1024,
        )
        .unwrap();
        let mut engine = SearchEngine::new(
            &words,
            &matrix,
            memo,
            SearchConfig {
                mode: Mode::Normal,
                max_guesses: 6,
                jobs: 1,
            },
            Arc::new(AtomicBool::new(false)),
        )
        .unwrap();
        let ExactValue::Feasible(solution) = engine.solve_root().unwrap() else {
            panic!("tiny dictionary should be feasible");
        };
        assert!(solution.worst_depth <= 2);
        assert_eq!(solution.total_guesses, 7);
    }

    #[test]
    fn legacy_vector_keys_are_migrated_to_bitset_keys() {
        let words =
            WordLists::from_text(&["cigar", "rebut"], &["cigar", "rebut", "crane"]).unwrap();
        let matrix = FeedbackMatrix::owned(&words);
        let directory = tempdir().unwrap();
        let path = directory.path().join("legacy.redb");
        let root = SearchState::root(&words, Mode::Normal, 3);
        let expected = ExactValue::Feasible(Solution {
            total_guesses: 3,
            worst_depth: 2,
            best_guess: words.answer_to_guess[0],
        });
        let mut old_memo =
            PersistentMemo::open(&path, &words.identity("normal", 3), 16 * 1024 * 1024).unwrap();
        old_memo
            .put(root.legacy_key(Mode::Normal), expected)
            .unwrap();
        old_memo.flush().unwrap();
        drop(old_memo);

        let memo =
            PersistentMemo::open(&path, &words.identity("normal", 3), 16 * 1024 * 1024).unwrap();
        let mut engine = SearchEngine::new(
            &words,
            &matrix,
            memo,
            SearchConfig {
                mode: Mode::Normal,
                max_guesses: 3,
                jobs: 1,
            },
            Arc::new(AtomicBool::new(false)),
        )
        .unwrap();
        assert_eq!(engine.solve_root().unwrap(), expected);
        assert_eq!(
            engine.memo.get(&root.key(Mode::Normal)).unwrap(),
            Some(expected)
        );
    }
}
