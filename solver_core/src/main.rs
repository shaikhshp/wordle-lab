use anyhow::{Context, Result, bail};
use clap::{Args, Parser, Subcommand, ValueEnum};
use serde::Serialize;
use std::collections::HashSet;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, mpsc};
use std::thread;
use std::time::Duration;
use wordle_optimal::ALL_GREEN;
use wordle_optimal::cache::PersistentMemo;
use wordle_optimal::feedback::{FeedbackMatrix, feedback_code, parse_pattern, pattern_text};
use wordle_optimal::policy::{
    PolicySummary, make_summary, materialize_policy, read_policy, verify_policy, write_policy,
    write_summary,
};
use wordle_optimal::search::{
    HeuristicChoice, SearchConfig, SearchEngine, heuristic_choice_for_state,
};
use wordle_optimal::state::{ExactValue, HardConstraint, Mode, SearchState, Solution};
use wordle_optimal::words::{Word, WordLists};

#[derive(Parser)]
#[command(
    name = "wordle-optimal",
    version,
    about = "Exact recursive Wordle solver"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    Matrix(CommonData),
    PrepareFallback(PrepareFallbackArgs),
    Build(BuildArgs),
    Suggest(SuggestArgs),
    Inspect(InspectArgs),
    Verify(VerifyArgs),
    Feedback { guess: String, answer: String },
}

#[derive(Args)]
struct PrepareFallbackArgs {
    #[command(flatten)]
    data: CommonData,
    #[arg(long, default_value = "work/solver-cache")]
    checkpoint_dir: PathBuf,
}

#[derive(Clone, Args)]
struct CommonData {
    #[arg(long, default_value = "data/answers.txt")]
    answers: PathBuf,
    #[arg(long, default_value = "data/allowed_guesses.txt")]
    guesses: PathBuf,
    #[arg(long, default_value = "data/historical_answers.txt")]
    historical_answers: PathBuf,
    #[arg(long, default_value = "work/solver-cache/feedback-v1.bin")]
    matrix: PathBuf,
    #[arg(long, default_value_t = 0)]
    jobs: usize,
}

#[derive(Args)]
struct BuildArgs {
    #[command(flatten)]
    data: CommonData,
    #[arg(long, default_value = "both")]
    mode: String,
    #[arg(long, default_value_t = 6)]
    max_guesses: u8,
    #[arg(long, default_value_t = 14.0)]
    memory_gb: f64,
    #[arg(long, default_value = "work/solver-cache")]
    checkpoint_dir: PathBuf,
    #[arg(long, default_value = "outputs")]
    output_dir: PathBuf,
}

#[derive(Args)]
struct SuggestArgs {
    #[command(flatten)]
    data: CommonData,
    #[arg(long)]
    mode: Mode,
    #[arg(long, default_value = "")]
    history: String,
    #[arg(long)]
    policy: Option<PathBuf>,
    #[arg(long, default_value_t = 6)]
    max_guesses: u8,
    #[arg(long, default_value_t = 14.0)]
    memory_gb: f64,
    #[arg(long, default_value = "work/solver-cache")]
    checkpoint_dir: PathBuf,
    #[arg(long, value_enum, default_value = "auto")]
    fallback_strategy: FallbackStrategy,
    #[arg(long, default_value_t = 10)]
    fallback_timeout: u64,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, ValueEnum)]
enum FallbackStrategy {
    Auto,
    Heuristic,
    Exact,
}

#[derive(Args)]
struct InspectArgs {
    #[arg(long)]
    policy: PathBuf,
    #[arg(long)]
    summary: Option<PathBuf>,
}

#[derive(Args)]
struct VerifyArgs {
    #[command(flatten)]
    data: CommonData,
    #[arg(long)]
    policy: PathBuf,
    #[arg(long, default_value = "work/solver-cache")]
    checkpoint_dir: PathBuf,
    #[arg(long, default_value_t = false)]
    audit: bool,
    #[arg(long, default_value_t = 2.0)]
    memory_gb: f64,
}

#[derive(Serialize)]
struct Suggestion {
    status: String,
    source: String,
    mode: Mode,
    turns_used: u8,
    turns_remaining: u8,
    candidate_count: usize,
    candidates: Vec<String>,
    best_guess: Option<String>,
    exact_total_remaining_guesses: Option<u32>,
    expected_remaining_guesses: Option<f64>,
    worst_remaining_depth: Option<u8>,
    guaranteed_within_six: bool,
    policy_node: Option<u32>,
    message: Option<String>,
    candidate_universe: String,
    certification: String,
    fallback_reason: Option<String>,
    search_timed_out: bool,
    heuristic_score: Option<f64>,
    expected_candidates_after_guess: Option<f64>,
    worst_case_candidates_after_guess: Option<usize>,
}

#[derive(Clone)]
struct PlayedGuess {
    word: Word,
    feedback: u8,
}

struct ParsedHistory {
    guesses: Vec<PlayedGuess>,
    turns_used: u8,
    turns_remaining: u8,
    hard_constraint: Option<HardConstraint>,
    solved: bool,
}

fn main() {
    if let Err(error) = run() {
        eprintln!("error: {error:#}");
        std::process::exit(1);
    }
}

fn run() -> Result<()> {
    let cli = Cli::parse();
    match cli.command {
        Command::Matrix(data) => {
            let words = WordLists::load(&data.answers, &data.guesses)?;
            let jobs = effective_jobs(data.jobs);
            FeedbackMatrix::ensure(&data.matrix, &words, jobs)?;
            println!(
                "created {} × {} feedback matrix at {}",
                words.guesses.len(),
                words.answers.len(),
                data.matrix.display()
            );
        }
        Command::PrepareFallback(args) => prepare_fallback(args)?,
        Command::Build(args) => build(args)?,
        Command::Suggest(args) => suggest(args)?,
        Command::Inspect(args) => inspect(args)?,
        Command::Verify(args) => verify(args)?,
        Command::Feedback { guess, answer } => {
            let code = feedback_code(Word::parse(&guess)?, Word::parse(&answer)?);
            println!("{}", pattern_text(code));
        }
    }
    Ok(())
}

fn prepare_fallback(args: PrepareFallbackArgs) -> Result<()> {
    let base = WordLists::load(&args.data.answers, &args.data.guesses)?;
    let historical = load_optional_words(&args.data.historical_answers)?;
    let recovery = recovery_word_lists(&base, &historical)?;
    let directory = fallback_storage_dir(&args.checkpoint_dir, &recovery);
    fs::create_dir_all(&directory)?;
    let matrix_path = directory.join("feedback-v1.bin");
    FeedbackMatrix::ensure(&matrix_path, &recovery, effective_jobs(args.data.jobs))?;
    println!(
        "created {} × {} fallback feedback matrix at {}",
        recovery.guesses.len(),
        recovery.answers.len(),
        matrix_path.display()
    );
    Ok(())
}

fn build(args: BuildArgs) -> Result<()> {
    if args.max_guesses == 0 || args.max_guesses > 10 {
        bail!("--max-guesses must be between 1 and 10");
    }
    let modes = match args.mode.to_ascii_lowercase().as_str() {
        "normal" => vec![Mode::Normal],
        "hard" => vec![Mode::Hard],
        "both" => vec![Mode::Normal, Mode::Hard],
        _ => bail!("--mode must be normal, hard, or both"),
    };
    let words = WordLists::load(&args.data.answers, &args.data.guesses)?;
    let jobs = effective_jobs(args.data.jobs);
    FeedbackMatrix::ensure(&args.data.matrix, &words, jobs)?;
    let matrix = FeedbackMatrix::open(&args.data.matrix, &words)?;
    fs::create_dir_all(&args.checkpoint_dir)?;
    fs::create_dir_all(&args.output_dir)?;
    let interrupted = install_interrupt_handler()?;
    let memory_bytes = memory_bytes(args.memory_gb)?;
    let mut summaries = Vec::<PolicySummary>::new();

    for mode in modes {
        if interrupted.load(Ordering::Relaxed) {
            bail!("build interrupted before starting {mode} mode");
        }
        eprintln!(
            "starting exact {mode}-mode build: {} answers, {} guesses, {} jobs",
            words.answers.len(),
            words.guesses.len(),
            jobs
        );
        let checkpoint = args.checkpoint_dir.join(format!("{mode}-v1.redb"));
        let has_normal_lower_cache =
            mode == Mode::Hard && args.checkpoint_dir.join("normal-v1.redb").exists();
        let primary_memory = if has_normal_lower_cache {
            memory_bytes.saturating_mul(3) / 4
        } else {
            memory_bytes
        };
        let memo = PersistentMemo::open(
            &checkpoint,
            &words.identity(mode.as_str(), args.max_guesses),
            primary_memory,
        )?;
        let mut engine = SearchEngine::new(
            &words,
            &matrix,
            memo,
            SearchConfig {
                mode,
                max_guesses: args.max_guesses,
                jobs,
            },
            interrupted.clone(),
        )?;
        if has_normal_lower_cache {
            let normal_checkpoint = args.checkpoint_dir.join("normal-v1.redb");
            let normal_memo = PersistentMemo::open(
                &normal_checkpoint,
                &words.identity(Mode::Normal.as_str(), args.max_guesses),
                memory_bytes.saturating_sub(primary_memory),
            )?;
            engine.attach_normal_lower_bound_cache(normal_memo);
            eprintln!(
                "using {} as an admissible hard-mode lower-bound cache",
                normal_checkpoint.display()
            );
        }
        let root = SearchState::root(&words, mode, args.max_guesses);
        let ExactValue::Feasible(root_solution) = engine.solve_root()? else {
            engine.memo.flush()?;
            bail!(
                "no policy can guarantee solving every answer within {} guesses in {mode} mode",
                args.max_guesses
            );
        };
        eprintln!(
            "certified {mode} root: {} total guesses, {:.6} average, worst {}",
            root_solution.total_guesses,
            root_solution.total_guesses as f64 / words.answers.len() as f64,
            root_solution.worst_depth
        );
        let policy = materialize_policy(&mut engine, &root)?;
        let policy_path = args.output_dir.join(format!("wordle-{mode}.policy.zst"));
        let summary_path = args.output_dir.join(format!("wordle-{mode}.summary.json"));
        let policy_sha = write_policy(&policy_path, &policy)?;
        let report = verify_policy(&policy, &words, &matrix, Some(&mut engine))?;
        if !report.valid {
            bail!("materialized {mode} policy failed verification");
        }
        engine.memo.flush()?;
        let exact_records = engine.memo.exact_record_count()?;
        let summary = make_summary(
            &policy,
            &words,
            &report,
            exact_records,
            engine.elapsed(),
            engine.stats.clone(),
            policy_sha,
        );
        write_summary(&summary_path, &summary)?;
        eprintln!(
            "wrote {} and {}",
            policy_path.display(),
            summary_path.display()
        );
        summaries.push(summary);
    }
    println!("{}", serde_json::to_string_pretty(&summaries)?);
    Ok(())
}

fn suggest(args: SuggestArgs) -> Result<()> {
    let words = WordLists::load(&args.data.answers, &args.data.guesses)?;
    let jobs = effective_jobs(args.data.jobs);
    FeedbackMatrix::ensure(&args.data.matrix, &words, jobs)?;
    let matrix = FeedbackMatrix::open(&args.data.matrix, &words)?;
    let historical_words = load_optional_words(&args.data.historical_answers)?;
    let recovery_words = recovery_word_lists(&words, &historical_words)?;
    let history = parse_history(&recovery_words, args.mode, args.max_guesses, &args.history)?;
    if history.solved {
        let response = Suggestion {
            status: "solved".to_string(),
            source: "history".to_string(),
            mode: args.mode,
            turns_used: history.turns_used,
            turns_remaining: history.turns_remaining,
            candidate_count: 0,
            candidates: Vec::new(),
            best_guess: None,
            exact_total_remaining_guesses: Some(0),
            expected_remaining_guesses: Some(0.0),
            worst_remaining_depth: Some(0),
            guaranteed_within_six: true,
            policy_node: None,
            message: Some("The history already ends in all green.".to_string()),
            candidate_universe: "accepted".to_string(),
            certification: "solved-feedback".to_string(),
            fallback_reason: None,
            search_timed_out: false,
            heuristic_score: None,
            expected_candidates_after_guess: None,
            worst_case_candidates_after_guess: None,
        };
        println!("{}", serde_json::to_string_pretty(&response)?);
        return Ok(());
    }

    let legacy_candidates = matching_answers(&words, &history.guesses, None);
    if legacy_candidates.is_empty() {
        return suggest_fallback(&args, &recovery_words, &historical_words, &history, jobs);
    }
    let state = SearchState::from_parts(
        legacy_candidates,
        history.turns_remaining,
        history.hard_constraint.clone(),
    );

    let candidate_names = state
        .answers
        .iter()
        .map(|answer| words.answer_text[*answer as usize].clone())
        .collect::<Vec<_>>();
    if let Some(policy_path) = args.policy.as_ref() {
        let policy = read_policy(policy_path)?;
        policy.validate_identity(&words, Some(args.mode))?;
        if let Some((node_id, node)) = policy.find_node(&state) {
            let solution = Solution {
                total_guesses: node.total_guesses,
                worst_depth: node.worst_depth,
                best_guess: node.best_guess,
            };
            print_suggestion(
                &words,
                &state,
                history.turns_used,
                solution,
                "policy",
                Some(node_id),
                candidate_names,
            )?;
            return Ok(());
        }
    }

    let interrupted = install_interrupt_handler()?;
    let checkpoint = args.checkpoint_dir.join(format!("{}-v1.redb", args.mode));
    let memo = PersistentMemo::open(
        &checkpoint,
        &words.identity(args.mode.as_str(), args.max_guesses),
        memory_bytes(args.memory_gb)?,
    )?;
    let mut engine = SearchEngine::new(
        &words,
        &matrix,
        memo,
        SearchConfig {
            mode: args.mode,
            max_guesses: args.max_guesses,
            jobs,
        },
        interrupted,
    )?;
    match engine.solve_state_public(&state)? {
        ExactValue::Feasible(solution) => print_suggestion(
            &words,
            &state,
            history.turns_used,
            solution,
            "exact-cache",
            None,
            candidate_names,
        )?,
        ExactValue::Infeasible => {
            let response = Suggestion {
                status: "no-guaranteed-policy".to_string(),
                source: "exact-cache".to_string(),
                mode: args.mode,
                turns_used: history.turns_used,
                turns_remaining: state.turns_remaining,
                candidate_count: state.answers.len(),
                candidates: candidate_names,
                best_guess: None,
                exact_total_remaining_guesses: None,
                expected_remaining_guesses: None,
                worst_remaining_depth: None,
                guaranteed_within_six: false,
                policy_node: None,
                message: Some(
                    "No strategy can guarantee all remaining candidates within the available turns."
                        .to_string(),
                ),
                candidate_universe: "legacy".to_string(),
                certification: "exact-infeasible".to_string(),
                fallback_reason: None,
                search_timed_out: false,
                heuristic_score: None,
                expected_candidates_after_guess: None,
                worst_case_candidates_after_guess: None,
            };
            println!("{}", serde_json::to_string_pretty(&response)?);
        }
    }
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn print_suggestion(
    words: &WordLists,
    state: &SearchState,
    turns_used: u8,
    solution: Solution,
    source: &str,
    policy_node: Option<u32>,
    candidates: Vec<String>,
) -> Result<()> {
    let response = Suggestion {
        status: "exact".to_string(),
        source: source.to_string(),
        mode: if state.hard_constraint.is_some() {
            Mode::Hard
        } else {
            Mode::Normal
        },
        turns_used,
        turns_remaining: state.turns_remaining,
        candidate_count: state.answers.len(),
        candidates,
        best_guess: Some(words.guess_text[solution.best_guess as usize].clone()),
        exact_total_remaining_guesses: Some(solution.total_guesses),
        expected_remaining_guesses: Some(
            solution.total_guesses as f64 / state.answers.len() as f64,
        ),
        worst_remaining_depth: Some(solution.worst_depth),
        guaranteed_within_six: solution.worst_depth <= state.turns_remaining,
        policy_node,
        message: None,
        candidate_universe: "legacy".to_string(),
        certification: if source == "policy" {
            "legacy-policy".to_string()
        } else {
            "exact".to_string()
        },
        fallback_reason: None,
        search_timed_out: false,
        heuristic_score: None,
        expected_candidates_after_guess: None,
        worst_case_candidates_after_guess: None,
    };
    println!("{}", serde_json::to_string_pretty(&response)?);
    Ok(())
}

fn suggest_fallback(
    args: &SuggestArgs,
    recovery_words: &WordLists,
    historical_words: &[String],
    history: &ParsedHistory,
    jobs: usize,
) -> Result<()> {
    let historical_set = historical_words
        .iter()
        .filter_map(|word| Word::parse(word).ok())
        .collect::<HashSet<_>>();
    let historical_candidates =
        matching_answers(recovery_words, &history.guesses, Some(&historical_set));
    let (candidate_universe, candidates) = if historical_candidates.is_empty() {
        (
            "accepted",
            matching_answers(recovery_words, &history.guesses, None),
        )
    } else {
        ("historical", historical_candidates)
    };
    let candidate_names = candidates
        .iter()
        .map(|answer| recovery_words.answer_text[*answer as usize].clone())
        .collect::<Vec<_>>();
    if candidates.is_empty() {
        let contradiction_turn = first_contradiction_turn(recovery_words, &history.guesses)
            .unwrap_or(history.turns_used as usize);
        let response = Suggestion {
            status: "contradictory-history".to_string(),
            source: "history".to_string(),
            mode: args.mode,
            turns_used: history.turns_used,
            turns_remaining: history.turns_remaining,
            candidate_count: 0,
            candidates: Vec::new(),
            best_guess: None,
            exact_total_remaining_guesses: None,
            expected_remaining_guesses: None,
            worst_remaining_depth: None,
            guaranteed_within_six: false,
            policy_node: None,
            message: Some(format!(
                "The feedback becomes inconsistent with every accepted word at turn {contradiction_turn}."
            )),
            candidate_universe: "accepted".to_string(),
            certification: "none".to_string(),
            fallback_reason: Some("No legacy answer matches the supplied history.".to_string()),
            search_timed_out: false,
            heuristic_score: None,
            expected_candidates_after_guess: None,
            worst_case_candidates_after_guess: None,
        };
        println!("{}", serde_json::to_string_pretty(&response)?);
        return Ok(());
    }

    let state = SearchState::from_parts(
        candidates,
        history.turns_remaining,
        history.hard_constraint.clone(),
    );
    if state.answers.len() == 1 && state.turns_remaining > 0 {
        let answer = state.answers[0] as usize;
        let best_guess = recovery_words.answer_to_guess[answer];
        let legal = state.is_guess_legal(recovery_words.guesses[best_guess as usize]);
        if legal {
            let response = Suggestion {
                status: "fallback-exact".to_string(),
                source: "singleton-endgame".to_string(),
                mode: args.mode,
                turns_used: history.turns_used,
                turns_remaining: state.turns_remaining,
                candidate_count: 1,
                candidates: candidate_names,
                best_guess: Some(recovery_words.guess_text[best_guess as usize].clone()),
                exact_total_remaining_guesses: Some(1),
                expected_remaining_guesses: Some(1.0),
                worst_remaining_depth: Some(1),
                guaranteed_within_six: true,
                policy_node: None,
                message: Some(
                    "The legacy list became empty; the recovered singleton is exact.".to_string(),
                ),
                candidate_universe: candidate_universe.to_string(),
                certification: "fallback-exact".to_string(),
                fallback_reason: Some("No legacy answer matches the supplied history.".to_string()),
                search_timed_out: false,
                heuristic_score: None,
                expected_candidates_after_guess: None,
                worst_case_candidates_after_guess: None,
            };
            println!("{}", serde_json::to_string_pretty(&response)?);
            return Ok(());
        }
    }
    if args.fallback_strategy == FallbackStrategy::Heuristic {
        let choice =
            compact_fallback_heuristic(recovery_words, &candidate_names, args.mode, &state)?;
        return print_fallback_heuristic(
            recovery_words,
            choice,
            &state,
            history,
            candidate_names,
            candidate_universe,
            false,
            None,
        );
    }
    let fallback_dir = fallback_storage_dir(&args.checkpoint_dir, recovery_words);
    fs::create_dir_all(&fallback_dir)?;
    let matrix_path = fallback_dir.join("feedback-v1.bin");
    FeedbackMatrix::ensure(&matrix_path, recovery_words, jobs)?;
    let matrix = FeedbackMatrix::open(&matrix_path, recovery_words)?;
    let interrupted = install_interrupt_handler()?;
    let checkpoint = fallback_dir.join(format!("{}-v1.redb", args.mode));
    let memo = PersistentMemo::open(
        &checkpoint,
        &recovery_words.identity(args.mode.as_str(), args.max_guesses),
        memory_bytes(args.memory_gb)?,
    )?;
    let mut engine = SearchEngine::new(
        recovery_words,
        &matrix,
        memo,
        SearchConfig {
            mode: args.mode,
            max_guesses: args.max_guesses,
            jobs,
        },
        interrupted.clone(),
    )?;

    let timeout = (args.fallback_strategy == FallbackStrategy::Auto)
        .then_some(Duration::from_secs(args.fallback_timeout));
    let (result, timed_out) = solve_with_timeout(&mut engine, &state, interrupted, timeout)?;
    if let Some(ExactValue::Feasible(solution)) = result {
        let response = Suggestion {
            status: "fallback-exact".to_string(),
            source: "fallback-exact-cache".to_string(),
            mode: args.mode,
            turns_used: history.turns_used,
            turns_remaining: state.turns_remaining,
            candidate_count: state.answers.len(),
            candidates: candidate_names,
            best_guess: Some(recovery_words.guess_text[solution.best_guess as usize].clone()),
            exact_total_remaining_guesses: Some(solution.total_guesses),
            expected_remaining_guesses: Some(
                solution.total_guesses as f64 / state.answers.len() as f64,
            ),
            worst_remaining_depth: Some(solution.worst_depth),
            guaranteed_within_six: solution.worst_depth <= state.turns_remaining,
            policy_node: None,
            message: Some(
                "The legacy list became empty; this move is exact for the recovered candidates."
                    .to_string(),
            ),
            candidate_universe: candidate_universe.to_string(),
            certification: "fallback-exact".to_string(),
            fallback_reason: Some("No legacy answer matches the supplied history.".to_string()),
            search_timed_out: false,
            heuristic_score: None,
            expected_candidates_after_guess: None,
            worst_case_candidates_after_guess: None,
        };
        println!("{}", serde_json::to_string_pretty(&response)?);
        return Ok(());
    }
    if let Some(ExactValue::Infeasible) = result {
        let choice = engine.heuristic_choice(&state)?;
        return print_fallback_heuristic(
            recovery_words,
            choice,
            &state,
            history,
            candidate_names,
            candidate_universe,
            false,
            Some("No exact policy can guarantee every recovered candidate in the turns left."),
        );
    }
    if timed_out {
        let choice =
            compact_fallback_heuristic(recovery_words, &candidate_names, args.mode, &state)?;
        return print_fallback_heuristic(
            recovery_words,
            choice,
            &state,
            history,
            candidate_names,
            candidate_universe,
            true,
            Some("Exact fallback search reached its time limit."),
        );
    }
    unreachable!("fallback exact search always returns a result or a timeout")
}

#[allow(clippy::too_many_arguments)]
fn print_fallback_heuristic(
    words: &WordLists,
    choice: Option<HeuristicChoice>,
    state: &SearchState,
    history: &ParsedHistory,
    candidates: Vec<String>,
    candidate_universe: &str,
    timed_out: bool,
    detail: Option<&str>,
) -> Result<()> {
    let message = detail.unwrap_or(
        "The legacy list became empty; this is a one-step heuristic, not a certified policy.",
    );
    let response = Suggestion {
        status: "fallback-heuristic".to_string(),
        source: "composite-heuristic".to_string(),
        mode: if state.hard_constraint.is_some() {
            Mode::Hard
        } else {
            Mode::Normal
        },
        turns_used: history.turns_used,
        turns_remaining: state.turns_remaining,
        candidate_count: state.answers.len(),
        candidates,
        best_guess: choice.map(|value| words.guess_text[value.best_guess as usize].clone()),
        exact_total_remaining_guesses: None,
        expected_remaining_guesses: None,
        worst_remaining_depth: None,
        guaranteed_within_six: false,
        policy_node: None,
        message: Some(message.to_string()),
        candidate_universe: candidate_universe.to_string(),
        certification: "heuristic".to_string(),
        fallback_reason: Some("No legacy answer matches the supplied history.".to_string()),
        search_timed_out: timed_out,
        heuristic_score: choice.map(|value| value.composite_score),
        expected_candidates_after_guess: choice.map(|value| value.expected_candidates_after_guess),
        worst_case_candidates_after_guess: choice
            .map(|value| value.worst_case_candidates_after_guess),
    };
    println!("{}", serde_json::to_string_pretty(&response)?);
    Ok(())
}

fn compact_fallback_heuristic(
    recovery_words: &WordLists,
    candidate_names: &[String],
    mode: Mode,
    original_state: &SearchState,
) -> Result<Option<HeuristicChoice>> {
    let compact_words = WordLists::from_strings(candidate_names, &recovery_words.guess_text)?;
    let compact_matrix = FeedbackMatrix::owned(&compact_words);
    let compact_state = SearchState::from_parts(
        (0..compact_words.answers.len() as u16).collect(),
        original_state.turns_remaining,
        original_state.hard_constraint.clone(),
    );
    Ok(heuristic_choice_for_state(
        &compact_words,
        &compact_matrix,
        mode,
        &compact_state,
    ))
}

fn inspect(args: InspectArgs) -> Result<()> {
    if let Some(summary) = args.summary {
        let value: serde_json::Value = serde_json::from_slice(&fs::read(summary)?)?;
        println!("{}", serde_json::to_string_pretty(&value)?);
        return Ok(());
    }
    let policy = read_policy(&args.policy)?;
    let root = &policy.nodes[policy.root_node as usize];
    let value = serde_json::json!({
        "format_version": policy.format_version,
        "engine_version": policy.engine_version,
        "mode": policy.mode,
        "max_guesses": policy.max_guesses,
        "answer_hash": policy.answer_hash,
        "guess_hash": policy.guess_hash,
        "answer_count": policy.answer_count,
        "guess_count": policy.guess_count,
        "policy_node_count": policy.nodes.len(),
        "root_best_guess_index": root.best_guess,
        "root_total_guesses": root.total_guesses,
        "root_expected_guesses": root.total_guesses as f64 / policy.answer_count as f64,
        "root_worst_depth": root.worst_depth,
    });
    println!("{}", serde_json::to_string_pretty(&value)?);
    Ok(())
}

fn verify(args: VerifyArgs) -> Result<()> {
    let words = WordLists::load(&args.data.answers, &args.data.guesses)?;
    let jobs = effective_jobs(args.data.jobs);
    FeedbackMatrix::ensure(&args.data.matrix, &words, jobs)?;
    let matrix = FeedbackMatrix::open(&args.data.matrix, &words)?;
    let policy = read_policy(&args.policy)?;
    policy.validate_identity(&words, None)?;
    let checkpoint = args.checkpoint_dir.join(format!("{}-v1.redb", policy.mode));
    let interrupted = install_interrupt_handler()?;
    let memo = PersistentMemo::open(
        &checkpoint,
        &words.identity(policy.mode.as_str(), policy.max_guesses),
        memory_bytes(args.memory_gb)?,
    )?;
    let mut engine = SearchEngine::new(
        &words,
        &matrix,
        memo,
        SearchConfig {
            mode: policy.mode,
            max_guesses: policy.max_guesses,
            jobs,
        },
        interrupted,
    )?;
    let report = verify_policy(&policy, &words, &matrix, Some(&mut engine))?;
    if args.audit {
        let root = SearchState::root(&words, policy.mode, policy.max_guesses);
        let audited = engine.audit_state(&root)?;
        let expected = &policy.nodes[policy.root_node as usize];
        if audited
            != ExactValue::Feasible(Solution {
                total_guesses: expected.total_guesses,
                worst_depth: expected.worst_depth,
                best_guess: expected.best_guess,
            })
        {
            bail!("root optimality audit disagrees with the policy");
        }
    }
    println!("{}", serde_json::to_string_pretty(&report)?);
    if !report.valid {
        bail!("policy verification failed");
    }
    Ok(())
}

fn parse_history(
    accepted_words: &WordLists,
    mode: Mode,
    max_guesses: u8,
    history: &str,
) -> Result<ParsedHistory> {
    let mut turns_used = 0_u8;
    let mut guesses = Vec::new();
    let mut hard_constraint = (mode == Mode::Hard).then(HardConstraint::default);
    if history.trim().is_empty() {
        return Ok(ParsedHistory {
            guesses,
            turns_used,
            turns_remaining: max_guesses,
            hard_constraint,
            solved: false,
        });
    }
    for item in history
        .split(',')
        .map(str::trim)
        .filter(|item| !item.is_empty())
    {
        let (guess_text, feedback_text) = item
            .split_once(':')
            .with_context(|| format!("history item must be WORD:FEEDBACK: {item:?}"))?;
        let normalized_guess = guess_text.trim().to_ascii_lowercase();
        let Some(guess_id) = accepted_words.guess_by_text.get(&normalized_guess).copied() else {
            bail!("history guess is not accepted: {guess_text:?}");
        };
        let guess = accepted_words.guesses[guess_id as usize];
        if hard_constraint
            .as_ref()
            .is_some_and(|constraint| !constraint.is_legal(guess))
        {
            bail!("history guess {guess_text:?} is illegal in hard mode");
        }
        let feedback = parse_pattern(feedback_text)?;
        turns_used += 1;
        if turns_used > max_guesses {
            bail!("history contains more than {max_guesses} guesses");
        }
        guesses.push(PlayedGuess {
            word: guess,
            feedback,
        });
        if feedback == ALL_GREEN {
            return Ok(ParsedHistory {
                guesses,
                turns_used,
                turns_remaining: max_guesses.saturating_sub(turns_used),
                hard_constraint,
                solved: true,
            });
        }
        hard_constraint = hard_constraint
            .as_ref()
            .map(|constraint| constraint.after_feedback(guess, feedback));
    }
    Ok(ParsedHistory {
        guesses,
        turns_used,
        turns_remaining: max_guesses.saturating_sub(turns_used),
        hard_constraint,
        solved: false,
    })
}

fn matching_answers(
    words: &WordLists,
    history: &[PlayedGuess],
    allowed: Option<&HashSet<Word>>,
) -> Vec<u16> {
    words
        .answers
        .iter()
        .enumerate()
        .filter(|(_, answer)| allowed.is_none_or(|set| set.contains(answer)))
        .filter(|(_, answer)| {
            history
                .iter()
                .all(|played| feedback_code(played.word, **answer) == played.feedback)
        })
        .map(|(index, _)| index as u16)
        .collect()
}

fn first_contradiction_turn(words: &WordLists, history: &[PlayedGuess]) -> Option<usize> {
    let mut remaining = (0..words.answers.len() as u16).collect::<Vec<_>>();
    for (index, played) in history.iter().enumerate() {
        remaining.retain(|answer| {
            feedback_code(played.word, words.answers[*answer as usize]) == played.feedback
        });
        if remaining.is_empty() {
            return Some(index + 1);
        }
    }
    None
}

fn load_optional_words(path: &PathBuf) -> Result<Vec<String>> {
    if !path.exists() {
        return Ok(Vec::new());
    }
    let text =
        fs::read_to_string(path).with_context(|| format!("failed to read {}", path.display()))?;
    let mut seen = HashSet::new();
    let mut words = Vec::new();
    for (line_number, line) in text.lines().enumerate() {
        let value = line.trim();
        if value.is_empty() || value.starts_with('#') {
            continue;
        }
        let parsed = Word::parse(value).with_context(|| {
            format!(
                "invalid historical word at {}:{}",
                path.display(),
                line_number + 1
            )
        })?;
        let normalized = parsed.text();
        if seen.insert(normalized.clone()) {
            words.push(normalized);
        }
    }
    Ok(words)
}

fn recovery_word_lists(base: &WordLists, historical: &[String]) -> Result<WordLists> {
    let mut accepted = base.guess_text.clone();
    let mut seen = accepted.iter().cloned().collect::<HashSet<_>>();
    let mut extras = historical
        .iter()
        .filter(|word| seen.insert((*word).clone()))
        .cloned()
        .collect::<Vec<_>>();
    extras.sort_unstable();
    accepted.extend(extras);
    WordLists::from_strings(&accepted, &accepted)
}

fn fallback_storage_dir(checkpoint_dir: &std::path::Path, words: &WordLists) -> PathBuf {
    checkpoint_dir
        .join("fallback")
        .join(&words.answer_hash[..16])
}

fn solve_with_timeout(
    engine: &mut SearchEngine<'_>,
    state: &SearchState,
    interrupted: Arc<AtomicBool>,
    timeout: Option<Duration>,
) -> Result<(Option<ExactValue>, bool)> {
    let Some(timeout) = timeout else {
        return Ok((Some(engine.solve_state_public(state)?), false));
    };
    let timed_out = Arc::new(AtomicBool::new(false));
    let timer_timed_out = timed_out.clone();
    let timer_interrupted = interrupted;
    let (finished_tx, finished_rx) = mpsc::channel();
    let timer = thread::spawn(move || {
        if finished_rx.recv_timeout(timeout).is_err() {
            timer_timed_out.store(true, Ordering::Relaxed);
            timer_interrupted.store(true, Ordering::Relaxed);
        }
    });
    let result = engine.solve_state_public(state);
    let _ = finished_tx.send(());
    let _ = timer.join();
    if timed_out.load(Ordering::Relaxed) {
        engine.memo.flush()?;
        return Ok((None, true));
    }
    Ok((Some(result?), false))
}

fn effective_jobs(jobs: usize) -> usize {
    if jobs == 0 {
        std::thread::available_parallelism().map_or(1, usize::from)
    } else {
        jobs
    }
}

fn memory_bytes(gigabytes: f64) -> Result<usize> {
    if !gigabytes.is_finite() || gigabytes <= 0.0 {
        bail!("--memory-gb must be a positive number");
    }
    Ok((gigabytes * 1024.0 * 1024.0 * 1024.0) as usize)
}

#[cfg(test)]
mod live_recovery_tests {
    use super::*;

    fn recovery_fixture() -> (WordLists, WordLists) {
        let base = WordLists::from_text(&["cigar"], &["cigar", "aster", "salet"]).unwrap();
        let recovery = recovery_word_lists(&base, &[]).unwrap();
        (base, recovery)
    }

    #[test]
    fn all_green_is_solved_for_an_accepted_nonlegacy_word() {
        let (_, recovery) = recovery_fixture();
        let parsed = parse_history(&recovery, Mode::Normal, 6, "aster:GGGGG").unwrap();
        assert!(parsed.solved);
        assert_eq!(parsed.turns_used, 1);
    }

    #[test]
    fn accepted_words_recover_when_legacy_candidates_are_empty() {
        let (base, recovery) = recovery_fixture();
        let parsed = parse_history(&recovery, Mode::Normal, 6, "cigar:BBBYG").unwrap();
        assert!(matching_answers(&base, &parsed.guesses, None).is_empty());
        let recovered = matching_answers(&recovery, &parsed.guesses, None);
        let names = recovered
            .iter()
            .map(|id| recovery.answer_text[*id as usize].as_str())
            .collect::<Vec<_>>();
        assert_eq!(names, vec!["aster"]);
    }

    #[test]
    fn historical_answers_are_added_without_changing_base_words() {
        let base = WordLists::from_text(&["cigar"], &["cigar", "salet"]).unwrap();
        let original_hash = base.guess_hash.clone();
        let recovery = recovery_word_lists(&base, &["aster".to_string()]).unwrap();
        assert_eq!(base.guess_hash, original_hash);
        assert!(recovery.guess_by_text.contains_key("aster"));
    }
}

fn install_interrupt_handler() -> Result<Arc<AtomicBool>> {
    let interrupted = Arc::new(AtomicBool::new(false));
    let signal = interrupted.clone();
    ctrlc::set_handler(move || {
        signal.store(true, Ordering::Relaxed);
    })
    .context("failed to install Ctrl-C handler")?;
    Ok(interrupted)
}
