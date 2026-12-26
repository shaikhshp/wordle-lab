use crate::feedback::FeedbackMatrix;
use crate::search::{SearchEngine, SearchStats};
use crate::state::{ExactValue, HardConstraint, Mode, SearchState, Solution};
use crate::words::{WordLists, sha256_hex};
use crate::{ALL_GREEN, ENGINE_VERSION};
use anyhow::{Context, Result, bail};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::fs::{self, File};
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::Path;
use std::time::Duration;

pub const POLICY_FORMAT_VERSION: u32 = 1;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PolicyEdge {
    pub feedback: u8,
    pub child: u32,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PolicyNode {
    pub answers: Vec<u16>,
    pub turns_remaining: u8,
    pub hard_constraint: Option<HardConstraint>,
    pub best_guess: u16,
    pub total_guesses: u32,
    pub worst_depth: u8,
    pub transitions: Vec<PolicyEdge>,
}

impl PolicyNode {
    pub fn state(&self) -> SearchState {
        SearchState::from_parts(
            self.answers.clone(),
            self.turns_remaining,
            self.hard_constraint.clone(),
        )
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PolicyArtifact {
    pub format_version: u32,
    pub engine_version: String,
    pub mode: Mode,
    pub max_guesses: u8,
    pub answer_hash: String,
    pub guess_hash: String,
    pub answer_count: usize,
    pub guess_count: usize,
    pub root_node: u32,
    pub nodes: Vec<PolicyNode>,
}

impl PolicyArtifact {
    pub fn validate_identity(&self, words: &WordLists, mode: Option<Mode>) -> Result<()> {
        if self.format_version != POLICY_FORMAT_VERSION {
            bail!(
                "policy format {} is unsupported; expected {}",
                self.format_version,
                POLICY_FORMAT_VERSION
            );
        }
        if self.answer_hash != words.answer_hash || self.guess_hash != words.guess_hash {
            bail!("policy word-list hashes do not match the current data");
        }
        if self.answer_count != words.answers.len() || self.guess_count != words.guesses.len() {
            bail!("policy word-list dimensions do not match the current data");
        }
        if let Some(requested_mode) = mode
            && requested_mode != self.mode
        {
            bail!("policy mode is {}, not {}", self.mode, requested_mode);
        }
        Ok(())
    }

    pub fn find_node(&self, state: &SearchState) -> Option<(u32, &PolicyNode)> {
        self.nodes.iter().enumerate().find_map(|(index, node)| {
            (node.turns_remaining == state.turns_remaining
                && node.hard_constraint == state.hard_constraint
                && node.answers == state.answers)
                .then_some((index as u32, node))
        })
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PolicySummary {
    pub policy_format_version: u32,
    pub engine_version: String,
    pub status: String,
    pub mode: Mode,
    pub objective: String,
    pub max_guesses: u8,
    pub answer_hash: String,
    pub guess_hash: String,
    pub answer_count: usize,
    pub guess_count: usize,
    pub optimal_opener: String,
    pub exact_total_guesses: u32,
    pub expected_guesses: f64,
    pub worst_case_guesses: u8,
    pub turn_histogram: BTreeMap<String, u32>,
    pub policy_node_count: usize,
    pub exact_cache_record_count: u64,
    pub root_lower_bound: u32,
    pub root_upper_bound: u32,
    pub runtime_seconds: f64,
    pub search_stats: SearchStats,
    pub policy_sha256: String,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct VerificationReport {
    pub valid: bool,
    pub mode: Mode,
    pub answers_verified: usize,
    pub policy_nodes_verified: usize,
    pub total_guesses: u32,
    pub expected_guesses: f64,
    pub worst_case_guesses: u8,
    pub turn_histogram: BTreeMap<String, u32>,
    pub hard_mode_legal: bool,
    pub all_solved_within_limit: bool,
    pub cache_records_checked: u64,
    pub cache_records_matched: bool,
}

pub fn materialize_policy(
    engine: &mut SearchEngine<'_>,
    root: &SearchState,
) -> Result<PolicyArtifact> {
    let mut nodes = Vec::new();
    let mut known = HashMap::<Vec<u8>, u32>::new();
    let root_node = visit_state(engine, root, &mut nodes, &mut known)?;
    Ok(PolicyArtifact {
        format_version: POLICY_FORMAT_VERSION,
        engine_version: ENGINE_VERSION.to_string(),
        mode: engine.config.mode,
        max_guesses: engine.config.max_guesses,
        answer_hash: engine.words.answer_hash.clone(),
        guess_hash: engine.words.guess_hash.clone(),
        answer_count: engine.words.answers.len(),
        guess_count: engine.words.guesses.len(),
        root_node,
        nodes,
    })
}

fn visit_state(
    engine: &mut SearchEngine<'_>,
    state: &SearchState,
    nodes: &mut Vec<PolicyNode>,
    known: &mut HashMap<Vec<u8>, u32>,
) -> Result<u32> {
    let key = state.key(engine.config.mode);
    if let Some(node) = known.get(&key) {
        return Ok(*node);
    }
    let ExactValue::Feasible(solution) = engine.solve_state_public(state)? else {
        bail!(
            "cannot materialize an infeasible state with {} answers",
            state.answers.len()
        );
    };
    let node_id = nodes.len() as u32;
    known.insert(key, node_id);
    nodes.push(PolicyNode {
        answers: state.answers.clone(),
        turns_remaining: state.turns_remaining,
        hard_constraint: state.hard_constraint.clone(),
        best_guess: solution.best_guess,
        total_guesses: solution.total_guesses,
        worst_depth: solution.worst_depth,
        transitions: Vec::new(),
    });

    let mut transitions = Vec::new();
    for (feedback, child_state) in engine.children_for_guess(state, solution.best_guess) {
        let child = visit_state(engine, &child_state, nodes, known)?;
        transitions.push(PolicyEdge { feedback, child });
    }
    transitions.sort_unstable_by_key(|edge| edge.feedback);
    nodes[node_id as usize].transitions = transitions;
    Ok(node_id)
}

pub fn write_policy(path: &Path, policy: &PolicyArtifact) -> Result<String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let temp = path.with_extension("policy.zst.tmp");
    let file = File::create(&temp)?;
    let writer = BufWriter::new(file);
    let mut encoder = zstd::stream::Encoder::new(writer, 12)?;
    serde_json::to_writer(&mut encoder, policy)?;
    let mut writer = encoder.finish()?;
    writer.flush()?;
    writer.get_ref().sync_all()?;
    fs::rename(&temp, path)?;
    Ok(sha256_hex(&fs::read(path)?))
}

pub fn read_policy(path: &Path) -> Result<PolicyArtifact> {
    let file =
        File::open(path).with_context(|| format!("failed to open policy {}", path.display()))?;
    let reader = BufReader::new(file);
    let decoder = zstd::stream::Decoder::new(reader)?;
    serde_json::from_reader(decoder)
        .with_context(|| format!("failed to decode policy {}", path.display()))
}

pub fn write_summary(path: &Path, summary: &PolicySummary) -> Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let temp = path.with_extension("json.tmp");
    let mut file = BufWriter::new(File::create(&temp)?);
    serde_json::to_writer_pretty(&mut file, summary)?;
    file.write_all(b"\n")?;
    file.flush()?;
    file.get_ref().sync_all()?;
    fs::rename(temp, path)?;
    Ok(())
}

pub fn read_summary(path: &Path) -> Result<PolicySummary> {
    let mut bytes = Vec::new();
    File::open(path)?.read_to_end(&mut bytes)?;
    Ok(serde_json::from_slice(&bytes)?)
}

pub fn verify_policy(
    policy: &PolicyArtifact,
    words: &WordLists,
    matrix: &FeedbackMatrix,
    mut engine: Option<&mut SearchEngine<'_>>,
) -> Result<VerificationReport> {
    policy.validate_identity(words, None)?;
    if policy.root_node as usize >= policy.nodes.len() {
        bail!("policy root node is out of range");
    }
    let mut cache_records_checked = 0_u64;
    let mut cache_records_matched = true;

    for (node_index, node) in policy.nodes.iter().enumerate() {
        if node.best_guess as usize >= words.guesses.len() {
            bail!("node {node_index} has an invalid guess index");
        }
        let state = node.state();
        if !state.is_guess_legal(words.guesses[node.best_guess as usize]) {
            bail!("node {node_index} contains an illegal hard-mode guess");
        }
        let mut expected_partitions = HashMap::new();
        for (pattern, child) in partition_state(words, matrix, &state, node.best_guess) {
            expected_partitions.insert(pattern, child);
        }
        if expected_partitions.len() != node.transitions.len() {
            bail!("node {node_index} transition count does not match its partitions");
        }
        let mut total = state.answers.len() as u32;
        let mut worst = 1_u8;
        for edge in &node.transitions {
            let Some(expected_child) = expected_partitions.remove(&edge.feedback) else {
                bail!("node {node_index} contains an impossible feedback edge");
            };
            let Some(child) = policy.nodes.get(edge.child as usize) else {
                bail!("node {node_index} points outside the policy");
            };
            if child.answers != expected_child.answers
                || child.turns_remaining != expected_child.turns_remaining
                || child.hard_constraint != expected_child.hard_constraint
            {
                bail!("node {node_index} edge does not match the exact feedback partition");
            }
            total = total.saturating_add(child.total_guesses);
            worst = worst.max(1 + child.worst_depth);
        }
        if total != node.total_guesses || worst != node.worst_depth {
            bail!("node {node_index} Bellman totals are inconsistent");
        }

        if let Some(engine) = engine.as_deref_mut() {
            cache_records_checked += 1;
            let expected = Solution {
                total_guesses: node.total_guesses,
                worst_depth: node.worst_depth,
                best_guess: node.best_guess,
            };
            match engine.cached_value(&state)? {
                Some(ExactValue::Feasible(solution)) if solution == expected => {}
                _ => cache_records_matched = false,
            }
        }
    }

    let mut histogram = [0_u32; 7];
    let mut total_guesses = 0_u32;
    let mut worst_case = 0_u8;
    let mut hard_mode_legal = true;
    let mut all_solved = true;
    for answer in 0..words.answers.len() as u16 {
        let mut node_id = policy.root_node;
        let mut turns = 0_u8;
        loop {
            let node = &policy.nodes[node_id as usize];
            let state = node.state();
            hard_mode_legal &= state.is_guess_legal(words.guesses[node.best_guess as usize]);
            turns += 1;
            let feedback = matrix.get(node.best_guess, answer);
            if feedback == ALL_GREEN {
                if turns as usize >= histogram.len() {
                    all_solved = false;
                } else {
                    histogram[turns as usize] += 1;
                    total_guesses += turns as u32;
                    worst_case = worst_case.max(turns);
                }
                break;
            }
            let Some(edge) = node
                .transitions
                .iter()
                .find(|edge| edge.feedback == feedback)
            else {
                all_solved = false;
                break;
            };
            node_id = edge.child;
            if turns >= policy.max_guesses {
                all_solved = false;
                break;
            }
        }
    }
    let turn_histogram = histogram_map(&histogram);
    Ok(VerificationReport {
        valid: hard_mode_legal
            && all_solved
            && cache_records_matched
            && total_guesses == policy.nodes[policy.root_node as usize].total_guesses,
        mode: policy.mode,
        answers_verified: words.answers.len(),
        policy_nodes_verified: policy.nodes.len(),
        total_guesses,
        expected_guesses: total_guesses as f64 / words.answers.len() as f64,
        worst_case_guesses: worst_case,
        turn_histogram,
        hard_mode_legal,
        all_solved_within_limit: all_solved && worst_case <= policy.max_guesses,
        cache_records_checked,
        cache_records_matched,
    })
}

fn partition_state(
    words: &WordLists,
    matrix: &FeedbackMatrix,
    state: &SearchState,
    guess: u16,
) -> Vec<(u8, SearchState)> {
    let guess_word = words.guesses[guess as usize];
    let mut buckets: [Vec<u16>; 243] = std::array::from_fn(|_| Vec::new());
    for answer in &state.answers {
        let pattern = matrix.get(guess, *answer);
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

pub fn make_summary(
    policy: &PolicyArtifact,
    words: &WordLists,
    report: &VerificationReport,
    exact_cache_record_count: u64,
    runtime: Duration,
    search_stats: SearchStats,
    policy_sha256: String,
) -> PolicySummary {
    let root = &policy.nodes[policy.root_node as usize];
    PolicySummary {
        policy_format_version: POLICY_FORMAT_VERSION,
        engine_version: ENGINE_VERSION.to_string(),
        status: "optimal-certified".to_string(),
        mode: policy.mode,
        objective:
            "minimum uniform expected guesses subject to solving every answer within six turns"
                .to_string(),
        max_guesses: policy.max_guesses,
        answer_hash: words.answer_hash.clone(),
        guess_hash: words.guess_hash.clone(),
        answer_count: words.answers.len(),
        guess_count: words.guesses.len(),
        optimal_opener: words.guess_text[root.best_guess as usize].clone(),
        exact_total_guesses: report.total_guesses,
        expected_guesses: report.expected_guesses,
        worst_case_guesses: report.worst_case_guesses,
        turn_histogram: report.turn_histogram.clone(),
        policy_node_count: policy.nodes.len(),
        exact_cache_record_count,
        root_lower_bound: root.total_guesses,
        root_upper_bound: root.total_guesses,
        runtime_seconds: runtime.as_secs_f64(),
        search_stats,
        policy_sha256,
    }
}

fn histogram_map(histogram: &[u32; 7]) -> BTreeMap<String, u32> {
    (1..=6)
        .map(|turn| (turn.to_string(), histogram[turn]))
        .collect()
}
