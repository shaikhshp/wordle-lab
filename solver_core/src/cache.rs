use crate::state::{ExactValue, Solution};
use anyhow::{Context, Result, bail};
use redb::{Database, ReadableDatabase, ReadableTable, ReadableTableMetadata, TableDefinition};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};

const STATES: TableDefinition<&[u8], &[u8]> = TableDefinition::new("exact_states_v1");
const PARTIALS: TableDefinition<&[u8], &[u8]> = TableDefinition::new("partial_states_v1");
const META: TableDefinition<&str, &[u8]> = TableDefinition::new("metadata_v1");
const IDENTITY_KEY: &str = "identity";

#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
pub struct PartialValue {
    pub lower_bound: u32,
    pub upper_bound: Option<u32>,
    pub upper_worst: Option<u8>,
    pub best_guess: Option<u16>,
}

#[derive(Default, Clone, Copy, Debug, Serialize)]
pub struct CacheStats {
    pub memory_hits: u64,
    pub disk_hits: u64,
    pub misses: u64,
    pub exact_writes: u64,
    pub flushes: u64,
}

pub struct PersistentMemo {
    database: Database,
    path: PathBuf,
    memory: HashMap<Vec<u8>, ExactValue>,
    pending: Vec<(Vec<u8>, ExactValue)>,
    approximate_memory_bytes: usize,
    memory_limit_bytes: usize,
    pub stats: CacheStats,
}

impl PersistentMemo {
    pub fn open(path: &Path, identity: &str, memory_limit_bytes: usize) -> Result<Self> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let database = Database::create(path)
            .with_context(|| format!("failed to open checkpoint database {}", path.display()))?;
        {
            let write = database.begin_write()?;
            {
                let mut meta = write.open_table(META)?;
                let existing_identity = meta
                    .get(IDENTITY_KEY)?
                    .map(|existing| existing.value().to_vec());
                match existing_identity {
                    Some(existing) if existing.as_slice() != identity.as_bytes() => {
                        bail!(
                            "checkpoint {} belongs to different word lists, mode, or turn limit",
                            path.display()
                        );
                    }
                    Some(_) => {}
                    None => {
                        meta.insert(IDENTITY_KEY, identity.as_bytes())?;
                    }
                }
                write.open_table(STATES)?;
                write.open_table(PARTIALS)?;
            }
            write.commit()?;
        }
        Ok(Self {
            database,
            path: path.to_path_buf(),
            memory: HashMap::new(),
            pending: Vec::new(),
            approximate_memory_bytes: 0,
            memory_limit_bytes: memory_limit_bytes.max(16 * 1024 * 1024),
            stats: CacheStats::default(),
        })
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    pub fn get(&mut self, key: &[u8]) -> Result<Option<ExactValue>> {
        if let Some(value) = self.memory.get(key) {
            self.stats.memory_hits += 1;
            return Ok(Some(*value));
        }
        let decoded = {
            let read = self.database.begin_read()?;
            let table = read.open_table(STATES)?;
            table
                .get(key)?
                .map(|value| decode_exact(value.value()))
                .transpose()?
        };
        if let Some(value) = decoded {
            self.stats.disk_hits += 1;
            self.insert_memory(key.to_vec(), value);
            Ok(Some(value))
        } else {
            self.stats.misses += 1;
            Ok(None)
        }
    }

    pub fn put(&mut self, key: Vec<u8>, value: ExactValue) -> Result<()> {
        self.insert_memory(key.clone(), value);
        self.pending.push((key, value));
        self.stats.exact_writes += 1;
        if self.pending.len() >= 512 {
            self.flush()?;
        }
        Ok(())
    }

    fn insert_memory(&mut self, key: Vec<u8>, value: ExactValue) {
        if !self.memory.contains_key(&key) {
            self.approximate_memory_bytes += key.len() + 80;
        }
        self.memory.insert(key, value);
    }

    pub fn put_partial(&self, key: &[u8], value: PartialValue) -> Result<()> {
        let encoded = serde_json::to_vec(&value)?;
        let write = self.database.begin_write()?;
        {
            let mut table = write.open_table(PARTIALS)?;
            table.insert(key, encoded.as_slice())?;
        }
        write.commit()?;
        Ok(())
    }

    pub fn get_partial(&self, key: &[u8]) -> Result<Option<PartialValue>> {
        let read = self.database.begin_read()?;
        let table = read.open_table(PARTIALS)?;
        table
            .get(key)?
            .map(|value| serde_json::from_slice(value.value()).map_err(Into::into))
            .transpose()
    }

    pub fn delete_partial(&self, key: &[u8]) -> Result<()> {
        let write = self.database.begin_write()?;
        {
            let mut table = write.open_table(PARTIALS)?;
            table.remove(key)?;
        }
        write.commit()?;
        Ok(())
    }

    pub fn flush(&mut self) -> Result<()> {
        if self.pending.is_empty() {
            return Ok(());
        }
        let write = self.database.begin_write()?;
        {
            let mut table = write.open_table(STATES)?;
            for (key, value) in self.pending.drain(..) {
                let encoded = encode_exact(value);
                table.insert(key.as_slice(), encoded.as_slice())?;
            }
        }
        write.commit()?;
        self.stats.flushes += 1;

        if self.approximate_memory_bytes > self.memory_limit_bytes {
            self.memory.clear();
            self.approximate_memory_bytes = 0;
        }
        Ok(())
    }

    pub fn exact_record_count(&self) -> Result<u64> {
        let read = self.database.begin_read()?;
        let table = read.open_table(STATES)?;
        Ok(table.len()?)
    }
}

impl Drop for PersistentMemo {
    fn drop(&mut self) {
        let _ = self.flush();
    }
}

fn encode_exact(value: ExactValue) -> Vec<u8> {
    match value {
        ExactValue::Infeasible => vec![0],
        ExactValue::Feasible(solution) => {
            let mut bytes = Vec::with_capacity(8);
            bytes.push(1);
            bytes.extend_from_slice(&solution.total_guesses.to_le_bytes());
            bytes.push(solution.worst_depth);
            bytes.extend_from_slice(&solution.best_guess.to_le_bytes());
            bytes
        }
    }
}

fn decode_exact(bytes: &[u8]) -> Result<ExactValue> {
    match bytes {
        [0] => Ok(ExactValue::Infeasible),
        [1, total @ ..] if total.len() == 7 => Ok(ExactValue::Feasible(Solution {
            total_guesses: u32::from_le_bytes(total[0..4].try_into().unwrap()),
            worst_depth: total[4],
            best_guess: u16::from_le_bytes(total[5..7].try_into().unwrap()),
        })),
        _ => bail!("checkpoint contains an invalid exact-state record"),
    }
}
