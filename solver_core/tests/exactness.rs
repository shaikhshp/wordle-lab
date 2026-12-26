use std::cmp::Ordering;
use std::collections::HashMap;
use std::sync::Arc;
use std::sync::atomic::AtomicBool;

use tempfile::tempdir;
use wordle_optimal::ALL_GREEN;
use wordle_optimal::cache::{PartialValue, PersistentMemo};
use wordle_optimal::feedback::FeedbackMatrix;
use wordle_optimal::policy::{
    POLICY_FORMAT_VERSION, materialize_policy, read_policy, verify_policy, write_policy,
};
use wordle_optimal::search::{SearchConfig, SearchEngine};
use wordle_optimal::state::{ExactValue, Mode, SearchState, Solution};
use wordle_optimal::words::WordLists;

fn fixture() -> WordLists {
    WordLists::from_text(
        &["cigar", "rebut", "sissy", "humph", "awake", "blush"],
        &[
            "cigar", "rebut", "sissy", "humph", "awake", "blush", "crane", "salet", "nymph",
        ],
    )
    .unwrap()
}

fn compare(words: &WordLists, left: Solution, right: Solution) -> Ordering {
    left.total_guesses
        .cmp(&right.total_guesses)
        .then_with(|| left.worst_depth.cmp(&right.worst_depth))
        .then_with(|| {
            words.guess_text[left.best_guess as usize]
                .cmp(&words.guess_text[right.best_guess as usize])
        })
}

fn brute_force(
    words: &WordLists,
    matrix: &FeedbackMatrix,
    mode: Mode,
    state: &SearchState,
    memo: &mut HashMap<Vec<u8>, ExactValue>,
) -> ExactValue {
    let key = state.key(mode);
    if let Some(value) = memo.get(&key) {
        return *value;
    }
    if state.answers.is_empty() || state.turns_remaining == 0 {
        return ExactValue::Infeasible;
    }
    if state.answers.len() == 1 {
        let guess = words.answer_to_guess[state.answers[0] as usize];
        let value = ExactValue::Feasible(Solution {
            total_guesses: 1,
            worst_depth: 1,
            best_guess: guess,
        });
        memo.insert(key, value);
        return value;
    }
    if state.turns_remaining == 1 {
        memo.insert(key, ExactValue::Infeasible);
        return ExactValue::Infeasible;
    }

    let mut best: Option<Solution> = None;
    for guess in &words.lexical_guess_order {
        let guess_word = words.guesses[*guess as usize];
        if !state.is_guess_legal(guess_word) {
            continue;
        }
        let mut buckets: [Vec<u16>; 243] = std::array::from_fn(|_| Vec::new());
        for answer in &state.answers {
            let pattern = matrix.get(*guess, *answer);
            if pattern != ALL_GREEN {
                buckets[pattern as usize].push(*answer);
            }
        }
        let populated = buckets.iter().filter(|bucket| !bucket.is_empty()).count();
        if populated == 1
            && buckets
                .iter()
                .find(|bucket| !bucket.is_empty())
                .unwrap()
                .len()
                == state.answers.len()
        {
            continue;
        }

        let mut total = state.answers.len() as u32;
        let mut worst = 1_u8;
        let mut feasible = true;
        for (pattern, answers) in buckets.into_iter().enumerate() {
            if answers.is_empty() {
                continue;
            }
            let child = state.child(answers, guess_word, pattern as u8);
            let ExactValue::Feasible(solution) = brute_force(words, matrix, mode, &child, memo)
            else {
                feasible = false;
                break;
            };
            total += solution.total_guesses;
            worst = worst.max(1 + solution.worst_depth);
        }
        if feasible {
            let candidate = Solution {
                total_guesses: total,
                worst_depth: worst,
                best_guess: *guess,
            };
            if best.is_none_or(|current| compare(words, candidate, current) == Ordering::Less) {
                best = Some(candidate);
            }
        }
    }
    let value = best.map_or(ExactValue::Infeasible, ExactValue::Feasible);
    memo.insert(key, value);
    value
}

fn exact_solve<'a>(
    words: &'a WordLists,
    matrix: &'a FeedbackMatrix,
    mode: Mode,
    jobs: usize,
    path: &std::path::Path,
) -> (ExactValue, SearchEngine<'a>) {
    let memo =
        PersistentMemo::open(path, &words.identity(mode.as_str(), 4), 16 * 1024 * 1024).unwrap();
    let mut engine = SearchEngine::new(
        words,
        matrix,
        memo,
        SearchConfig {
            mode,
            max_guesses: 4,
            jobs,
        },
        Arc::new(AtomicBool::new(false)),
    )
    .unwrap();
    let value = engine.solve_root().unwrap();
    (value, engine)
}

#[test]
fn exact_search_matches_independent_brute_force_in_both_modes() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    for mode in [Mode::Normal, Mode::Hard] {
        let directory = tempdir().unwrap();
        let root = SearchState::root(&words, mode, 4);
        let brute = brute_force(&words, &matrix, mode, &root, &mut HashMap::new());
        let (exact, _) = exact_solve(
            &words,
            &matrix,
            mode,
            2,
            &directory.path().join(format!("{mode}.redb")),
        );
        assert_eq!(exact, brute);
    }
}

#[test]
fn checkpoints_resume_and_parallel_order_is_deterministic() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    let directory = tempdir().unwrap();
    let path = directory.path().join("resume.redb");
    let (single, mut first_engine) = exact_solve(&words, &matrix, Mode::Normal, 1, &path);
    let root = SearchState::root(&words, Mode::Normal, 4);
    let first_policy = materialize_policy(&mut first_engine, &root).unwrap();
    let first_policy_path = directory.path().join("single.policy.zst");
    let first_hash = write_policy(&first_policy_path, &first_policy).unwrap();
    first_engine.memo.flush().unwrap();
    drop(first_engine);

    let (resumed, resumed_engine) = exact_solve(&words, &matrix, Mode::Normal, 4, &path);
    assert_eq!(single, resumed);
    assert!(resumed_engine.memo.stats.disk_hits > 0);

    let other_path = directory.path().join("parallel.redb");
    let (parallel, mut parallel_engine) =
        exact_solve(&words, &matrix, Mode::Normal, 4, &other_path);
    assert_eq!(single, parallel);
    let parallel_policy = materialize_policy(&mut parallel_engine, &root).unwrap();
    let parallel_policy_path = directory.path().join("parallel.policy.zst");
    let parallel_hash = write_policy(&parallel_policy_path, &parallel_policy).unwrap();
    assert_eq!(first_hash, parallel_hash);
}

#[test]
fn saved_partial_bounds_and_incumbent_preserve_the_exact_optimum() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    let mode = Mode::Hard;
    let root = SearchState::root(&words, mode, 4);
    let expected = brute_force(&words, &matrix, mode, &root, &mut HashMap::new());
    let ExactValue::Feasible(solution) = expected else {
        panic!("fixture root must be feasible");
    };

    let directory = tempdir().unwrap();
    let path = directory.path().join("partial-resume.redb");
    let memo = PersistentMemo::open(&path, &words.identity(mode.as_str(), 4), 1 << 24).unwrap();
    memo.put_partial(
        &root.key(mode),
        PartialValue {
            lower_bound: solution.total_guesses.saturating_sub(1),
            upper_bound: Some(solution.total_guesses),
            upper_worst: Some(solution.worst_depth),
            best_guess: Some(solution.best_guess),
        },
    )
    .unwrap();

    let mut engine = SearchEngine::new(
        &words,
        &matrix,
        memo,
        SearchConfig {
            mode,
            max_guesses: 4,
            jobs: 2,
        },
        Arc::new(AtomicBool::new(false)),
    )
    .unwrap();
    assert_eq!(engine.solve_root().unwrap(), expected);
    assert!(engine.memo.get_partial(&root.key(mode)).unwrap().is_none());
}

#[test]
fn policy_round_trip_replays_every_answer() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    let directory = tempdir().unwrap();
    let path = directory.path().join("policy.redb");
    let (value, mut engine) = exact_solve(&words, &matrix, Mode::Normal, 2, &path);
    assert!(matches!(value, ExactValue::Feasible(_)));
    let root = SearchState::root(&words, Mode::Normal, 4);
    let policy = materialize_policy(&mut engine, &root).unwrap();
    let policy_path = directory.path().join("tiny.policy.zst");
    write_policy(&policy_path, &policy).unwrap();
    let loaded = read_policy(&policy_path).unwrap();
    let report = verify_policy(&loaded, &words, &matrix, Some(&mut engine)).unwrap();
    assert!(report.valid);
    assert_eq!(report.answers_verified, words.answers.len());
}

#[test]
fn checkpoint_identity_mismatch_is_rejected() {
    let directory = tempdir().unwrap();
    let path = directory.path().join("identity.redb");
    drop(PersistentMemo::open(&path, "first", 1024).unwrap());
    assert!(PersistentMemo::open(&path, "second", 1024).is_err());
}

#[test]
fn pruning_bounds_do_not_exceed_brute_force_values() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    for mode in [Mode::Normal, Mode::Hard] {
        let directory = tempdir().unwrap();
        let path = directory.path().join(format!("bounds-{mode}.redb"));
        let memo = PersistentMemo::open(&path, &words.identity(mode.as_str(), 4), 1 << 24).unwrap();
        let mut engine = SearchEngine::new(
            &words,
            &matrix,
            memo,
            SearchConfig {
                mode,
                max_guesses: 4,
                jobs: 2,
            },
            Arc::new(AtomicBool::new(false)),
        )
        .unwrap();
        let root = SearchState::root(&words, mode, 4);
        let mut states = vec![root.clone()];
        for guess in &words.lexical_guess_order {
            states.extend(
                engine
                    .children_for_guess(&root, *guess)
                    .into_iter()
                    .map(|(_, child)| child),
            );
        }
        let mut brute_memo = HashMap::new();
        for state in states {
            let exact = brute_force(&words, &matrix, mode, &state, &mut brute_memo);
            let bound = engine.admissible_lower_bound(&state).unwrap();
            match exact {
                ExactValue::Feasible(solution) => {
                    let (lower_total, lower_worst) = bound.expect("feasible state has a bound");
                    assert!(lower_total <= solution.total_guesses);
                    assert!(lower_worst <= solution.worst_depth);
                }
                ExactValue::Infeasible => {}
            }
        }
    }
}

#[test]
fn interruption_flushes_and_resume_reuses_completed_work() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    let directory = tempdir().unwrap();
    let path = directory.path().join("interrupt.redb");
    let interrupted = Arc::new(AtomicBool::new(false));
    let memo =
        PersistentMemo::open(&path, &words.identity(Mode::Normal.as_str(), 4), 1 << 24).unwrap();
    let mut engine = SearchEngine::new(
        &words,
        &matrix,
        memo,
        SearchConfig {
            mode: Mode::Normal,
            max_guesses: 4,
            jobs: 1,
        },
        interrupted.clone(),
    )
    .unwrap();
    let completed = SearchState::from_parts(vec![0, 1, 2], 3, None);
    assert!(engine.solve_state_public(&completed).is_ok());
    engine.memo.flush().unwrap();
    let records = engine.memo.exact_record_count().unwrap();
    interrupted.store(true, std::sync::atomic::Ordering::Relaxed);
    assert!(engine.solve_root().is_err());
    drop(engine);

    let memo =
        PersistentMemo::open(&path, &words.identity(Mode::Normal.as_str(), 4), 1 << 24).unwrap();
    let mut resumed = SearchEngine::new(
        &words,
        &matrix,
        memo,
        SearchConfig {
            mode: Mode::Normal,
            max_guesses: 4,
            jobs: 2,
        },
        Arc::new(AtomicBool::new(false)),
    )
    .unwrap();
    assert!(resumed.solve_state_public(&completed).is_ok());
    assert!(resumed.memo.stats.disk_hits > 0);
    assert!(resumed.solve_root().is_ok());
    assert!(resumed.memo.exact_record_count().unwrap() >= records);
}

#[test]
fn corrupt_cache_and_stale_matrix_are_rejected() {
    let words = fixture();
    let directory = tempdir().unwrap();
    let corrupt = directory.path().join("corrupt.redb");
    std::fs::write(&corrupt, b"not a redb database").unwrap();
    assert!(PersistentMemo::open(&corrupt, "identity", 1024).is_err());

    let matrix_path = directory.path().join("feedback.bin");
    FeedbackMatrix::ensure(&matrix_path, &words, 1).unwrap();
    let changed = WordLists::from_text(
        &["cigar", "rebut", "sissy", "humph", "awake", "floss"],
        &[
            "cigar", "rebut", "sissy", "humph", "awake", "floss", "crane", "salet", "nymph",
        ],
    )
    .unwrap();
    assert!(FeedbackMatrix::open(&matrix_path, &changed).is_err());
}

#[test]
fn policy_format_and_word_list_hash_mismatches_are_rejected() {
    let words = fixture();
    let matrix = FeedbackMatrix::owned(&words);
    let directory = tempdir().unwrap();
    let (_, mut engine) = exact_solve(
        &words,
        &matrix,
        Mode::Normal,
        1,
        &directory.path().join("format.redb"),
    );
    let root = SearchState::root(&words, Mode::Normal, 4);
    let mut policy = materialize_policy(&mut engine, &root).unwrap();
    policy.format_version = POLICY_FORMAT_VERSION + 1;
    assert!(
        policy
            .validate_identity(&words, Some(Mode::Normal))
            .is_err()
    );
    policy.format_version = POLICY_FORMAT_VERSION;

    let changed = WordLists::from_text(
        &["cigar", "rebut", "sissy", "humph", "awake", "floss"],
        &[
            "cigar", "rebut", "sissy", "humph", "awake", "floss", "crane", "salet", "nymph",
        ],
    )
    .unwrap();
    assert!(
        policy
            .validate_identity(&changed, Some(Mode::Normal))
            .is_err()
    );
}
