pub mod cache;
pub mod feedback;
pub mod policy;
pub mod search;
pub mod state;
pub mod words;

pub const ENGINE_VERSION: &str = env!("CARGO_PKG_VERSION");
pub const MAX_GUESSES: u8 = 6;
pub const PATTERN_COUNT: usize = 243;
pub const ALL_GREEN: u8 = 242;
pub const INFINITY: u32 = u32::MAX / 8;
