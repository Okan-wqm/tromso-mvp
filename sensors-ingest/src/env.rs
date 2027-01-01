//! The service's settings from the environment (compose). No secret is ever read from the environment: the database
//! password and the broker passwords come from files (docker secrets).
//!
//! | Variable | Default | Meaning |
//! |---|---|---|
//! | `INGEST_DB` | (required) | libpq string without password, e.g. `host=db dbname=balik user=sensors_ingest` |
//! | `INGEST_DB_PASSWORD_FILE` | `/run/secrets/sensors_ingest_db` | the role's password (first line; an empty one is refused) |
//! | `INGEST_SECRETS_DIR` | `/run/secrets` | where each connection's `secret_file` is |
//! | `INGEST_MQTT_CA_FILE` | `/etc/ssl/certs/ca-certificates.crt` | CA bundle for TLS connections |
//! | `INGEST_HTTP` | `0.0.0.0:8080` | /healthz and /decode |
//! | `INGEST_BATCH_MS` | 250 | longest wait before a batch is committed, 1 to 10000: a reading is on no page before it |
//! | `INGEST_BATCH_MAX` | 20000 | largest batch (messages), 1 to 200000 |
//! | `INGEST_BATCH_BYTES` | 33554432 | largest batch (payload bytes, 32 MiB), 1048576 to 268435456: a flood of large messages closes it early |
//! | `INGEST_QUEUE` | 40000 | queue between readers and writer, 20000 (the broker's window, `max_inflight_messages`) to 400000 |
//! | `INGEST_QUEUE_BYTES` | 67108864 | the same queue in payload bytes (64 MiB), 1048576 to 4294967295: bounds the ingest's memory whatever the broker |
//! | `RUST_LOG` | info | what the log says: error, warn, info, debug or trace (a farm sets `INGEST_LOG` in farm.env, the development stack `SENSORS_INGEST_LOG`) |
//!
//! A number out of its range, like any other value that cannot be used, stops the start with its name ("settings
//! refused"). A log level that is none of the five does not: it is taken as info and said, because no reading of live fish
//! should stop for a spelling mistake in the log's setting. A name that begins with `INGEST_` and is none of these is said
//! too (`unknown`): a misspelt setting is otherwise a setting that is silently not there.

use crate::service::{MAX_BATCH_MS, Settings};
use crate::supervisor::Options;
use std::ops::RangeInclusive;
use std::str::FromStr;

/// What the log can be told to say, the least first.
pub const LOG_LEVELS: [&str; 5] = ["error", "warn", "info", "debug", "trace"];

/// Every variable of the table that begins with `INGEST_` (`unknown`).
const NAMES: &[&str] = &[
    "INGEST_DB",
    "INGEST_DB_PASSWORD_FILE",
    "INGEST_SECRETS_DIR",
    "INGEST_MQTT_CA_FILE",
    "INGEST_HTTP",
    "INGEST_BATCH_MS",
    "INGEST_BATCH_MAX",
    "INGEST_BATCH_BYTES",
    "INGEST_QUEUE",
    "INGEST_QUEUE_BYTES",
    #[cfg(feature = "failpoints")]
    "INGEST_FAILPOINT_ABORT_AFTER_COMMIT",
];

/// The level the log is set to, and what is wrong with the one asked for, when it is none of `LOG_LEVELS` (then info:
/// an unknown word is otherwise read as the name of a module, and the log stays empty, its errors too).
pub fn log_level(asked: Option<&str>) -> (&'static str, Option<String>) {
    let word = asked.map(str::trim).filter(|s| !s.is_empty()).unwrap_or("info");
    match LOG_LEVELS.iter().find(|level| level.eq_ignore_ascii_case(word)) {
        Some(level) => (level, None),
        None => ("info", Some(format!("RUST_LOG={word:?} is none of {}: info is used", LOG_LEVELS.join(", ")))),
    }
}

/// The names of the environment that begin with `INGEST_` and are no setting. Only names: a value may be a secret.
pub fn unknown(names: impl Iterator<Item = String>) -> Vec<String> {
    let mut found: Vec<String> = names.filter(|n| n.starts_with("INGEST_") && !NAMES.contains(&n.as_str())).collect();
    found.sort();
    found
}

/// A whole number of its range, or the default where it is not set.
fn num(
    var: &impl Fn(&str) -> Option<String>,
    name: &str,
    default: u64,
    range: RangeInclusive<u64>,
) -> Result<u64, String> {
    match var(name) {
        None => Ok(default),
        Some(s) => s
            .trim()
            .parse()
            .ok()
            .filter(|v| range.contains(v))
            .ok_or_else(|| format!("{name}={s:?} is not a whole number from {} to {}", range.start(), range.end())),
    }
}

/// `num` as a size in memory.
fn size(
    var: &impl Fn(&str) -> Option<String>,
    name: &str,
    default: usize,
    range: RangeInclusive<u64>,
) -> Result<usize, String> {
    let v = num(var, name, default as u64, range)?;
    usize::try_from(v).map_err(|_| format!("{name}={v} is more than this machine can count"))
}

/// Builds the options from a variable lookup and a file reader (both injected for tests).
pub fn options(
    var: impl Fn(&str) -> Option<String>,
    read: impl Fn(&str) -> std::io::Result<String>,
) -> Result<Options, String> {
    let conninfo = var("INGEST_DB").filter(|s| !s.trim().is_empty()).ok_or("INGEST_DB is not set")?;
    let parsed = tokio_postgres::Config::from_str(&conninfo).map_err(|e| format!("INGEST_DB: {e}"))?;
    if parsed.get_password().is_some() {
        return Err("INGEST_DB must not hold a password: put it in INGEST_DB_PASSWORD_FILE".into());
    }
    let pw_file = var("INGEST_DB_PASSWORD_FILE").unwrap_or_else(|| "/run/secrets/sensors_ingest_db".into());
    let password = read(&pw_file).map_err(|e| format!("INGEST_DB_PASSWORD_FILE {pw_file}: {e}"))?;
    let password = password.lines().next().unwrap_or("").to_string();
    if password.trim().is_empty() {
        return Err(format!("INGEST_DB_PASSWORD_FILE {pw_file}: no password on its first line"));
    }
    const MIB: u64 = 1024 * 1024;
    let mut settings = Settings::new(&conninfo);
    settings.password = Some(password);
    settings.batch_ms = num(&var, "INGEST_BATCH_MS", settings.batch_ms, 1..=MAX_BATCH_MS)?;
    settings.batch_max = size(&var, "INGEST_BATCH_MAX", settings.batch_max, 1..=200_000)?;
    settings.batch_bytes = size(&var, "INGEST_BATCH_BYTES", settings.batch_bytes, MIB..=256 * MIB)?;
    // at least the broker's window: what it sends unacknowledged has a place while a batch is written (the README's
    // memory figures; `mqtt::PARK_MESSAGES` is held against mosquitto.conf by a test)
    let queue_capacity = size(&var, "INGEST_QUEUE", 40_000, crate::mqtt::PARK_MESSAGES as u64..=400_000)?;
    let queue_bytes = size(&var, "INGEST_QUEUE_BYTES", crate::service::QUEUE_BYTES, MIB..=u64::from(u32::MAX))?;
    let http = var("INGEST_HTTP").unwrap_or_else(|| "0.0.0.0:8080".into());
    let http_addr = Some(http.parse().map_err(|e| format!("INGEST_HTTP={http:?}: {e}"))?);
    Ok(Options {
        settings,
        secrets_dir: var("INGEST_SECRETS_DIR").unwrap_or_else(|| "/run/secrets".into()).into(),
        ca_file: var("INGEST_MQTT_CA_FILE").unwrap_or_else(|| "/etc/ssl/certs/ca-certificates.crt".into()),
        queue_capacity,
        queue_bytes,
        http_addr,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;

    fn run(vars: &[(&str, &str)], files: &[(&str, &str)]) -> Result<Options, String> {
        let v: HashMap<String, String> = vars.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect();
        let f: HashMap<String, String> = files.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect();
        options(
            |k| v.get(k).cloned(),
            |p| f.get(p).cloned().ok_or_else(|| std::io::Error::new(std::io::ErrorKind::NotFound, p.to_string())),
        )
    }

    #[test]
    fn defaults_and_the_password_from_its_file() {
        let o = run(
            &[("INGEST_DB", "host=db dbname=balik user=sensors_ingest")],
            &[("/run/secrets/sensors_ingest_db", "s3cret\n")],
        )
        .unwrap();
        assert_eq!(o.settings.conninfo, "host=db dbname=balik user=sensors_ingest");
        assert_eq!(o.settings.password.as_deref(), Some("s3cret"));
        assert_eq!(o.settings.role, None);
        // bench: a 20000-message broker window drains 9074 msg/s, a 5000 window 5278 (BENCH.md)
        assert_eq!((o.settings.batch_ms, o.settings.batch_max, o.queue_capacity), (250, 20_000, 40_000));
        assert_eq!(o.settings.batch_bytes, 32 * 1024 * 1024);
        assert_eq!(o.queue_bytes, 64 * 1024 * 1024);
        assert_eq!(o.http_addr, Some("0.0.0.0:8080".parse().unwrap()));
        assert_eq!(o.secrets_dir, std::path::PathBuf::from("/run/secrets"));
    }

    #[test]
    fn a_missing_database_or_password_file_or_a_bad_number_is_refused_with_its_name() {
        assert!(run(&[], &[]).unwrap_err().contains("INGEST_DB"));
        assert!(run(&[("INGEST_DB", "host=db")], &[]).unwrap_err().contains("sensors_ingest_db"));
        let e =
            run(&[("INGEST_DB", "host=db"), ("INGEST_BATCH_MS", "soon")], &[("/run/secrets/sensors_ingest_db", "x")])
                .unwrap_err();
        assert!(e.contains("INGEST_BATCH_MS"), "{e}");
        let e = run(&[("INGEST_DB", "host=db"), ("INGEST_QUEUE", "0")], &[("/run/secrets/sensors_ingest_db", "x")])
            .unwrap_err();
        assert!(e.contains("INGEST_QUEUE"), "{e}");
        let e = run(
            &[("INGEST_DB", "host=db"), ("INGEST_QUEUE_BYTES", "4294967296")],
            &[("/run/secrets/sensors_ingest_db", "x")],
        )
        .unwrap_err();
        assert!(e.contains("INGEST_QUEUE_BYTES"), "{e}");
    }

    const DB: (&str, &str) = ("INGEST_DB", "host=db port=5432 dbname=balik user=sensors_ingest");
    const PW: (&str, &str) = ("/run/secrets/sensors_ingest_db", "x\n");

    #[test]
    fn every_number_has_a_lowest_and_a_highest_value_and_one_past_either_is_refused_by_name() {
        for (name, low, high) in [
            ("INGEST_BATCH_MS", 1u64, 10_000u64),
            ("INGEST_BATCH_MAX", 1, 200_000),
            ("INGEST_BATCH_BYTES", 1_048_576, 268_435_456),
            ("INGEST_QUEUE", 20_000, 400_000),
            ("INGEST_QUEUE_BYTES", 1_048_576, 4_294_967_295),
        ] {
            for taken in [low, high] {
                assert!(run(&[DB, (name, &taken.to_string())], &[PW]).is_ok(), "{name}={taken}");
            }
            // the last is what stopped the program in tokio's own check instead of here
            for refused in [(low - 1).to_string(), (high + 1).to_string(), u64::MAX.to_string(), "".into(), "-5".into()]
            {
                let e = run(&[DB, (name, &refused)], &[PW]).unwrap_err();
                assert!(e.contains(name) && e.contains(&low.to_string()) && e.contains(&high.to_string()), "{e}");
            }
        }
    }

    #[test]
    fn both_tables_name_every_setting_once_and_nothing_else() {
        let here: Vec<&str> = include_str!("env.rs").lines().filter_map(|l| l.strip_prefix("//! | `")).collect();
        let readme: Vec<&str> = include_str!("../README.md").lines().filter_map(|l| l.strip_prefix("  | `")).collect();
        for rows in [here, readme] {
            let named: Vec<&str> = rows.iter().filter_map(|l| l.split('`').next()).collect();
            let known = NAMES.iter().filter(|n| !n.contains("FAILPOINT")).chain(&["RUST_LOG"]);
            assert_eq!(named, known.copied().collect::<Vec<&str>>());
        }
    }

    #[test]
    fn what_the_compose_files_give_starts_as_before() {
        // deploy/compose.yml: INGEST_DB, INGEST_HTTP, RUST_LOG; docker-compose.yml: INGEST_DB, RUST_LOG; e2e: INGEST_BATCH_MS too
        for vars in [&[DB, ("INGEST_HTTP", "127.0.0.1:8080")][..], &[DB][..], &[DB, ("INGEST_BATCH_MS", "250")][..]] {
            let o = run(vars, &[PW]).unwrap();
            assert_eq!(
                (o.settings.batch_ms, o.settings.batch_max, o.settings.batch_bytes, o.queue_capacity, o.queue_bytes),
                (250, 20_000, 32 * 1024 * 1024, 40_000, 64 * 1024 * 1024)
            );
        }
        for compose in [include_str!("../../docker-compose.yml"), include_str!("../../deploy/compose.yml")] {
            let given: Vec<String> =
                compose.lines().filter_map(|l| l.trim().split_once(':').map(|(name, _)| name.to_string())).collect();
            assert!(given.iter().any(|n| n == "INGEST_DB"));
            assert_eq!(unknown(given.into_iter()), Vec::<String>::new());
        }
        assert_eq!(log_level(Some("info")), ("info", None));
    }

    #[test]
    fn an_empty_password_file_is_refused_with_its_name() {
        for text in ["", "\n", "  \nsecond line\n"] {
            let e = run(&[DB], &[("/run/secrets/sensors_ingest_db", text)]).unwrap_err();
            assert!(e.contains("/run/secrets/sensors_ingest_db") && e.contains("no password"), "{e}");
        }
    }

    #[test]
    fn a_log_level_is_one_of_five_words_and_any_other_is_info_and_said() {
        for (asked, level) in [
            (None, "info"),
            (Some(""), "info"),
            (Some("warn"), "warn"),
            (Some(" WARN "), "warn"),
            (Some("trace"), "trace"),
        ] {
            assert_eq!(log_level(asked), (level, None), "{asked:?}");
        }
        // each of these left the log without a line, its errors too
        for asked in ["warning", "inffo", "off", "sensors_ingest=debug"] {
            let (level, wrong) = log_level(Some(asked));
            assert_eq!(level, "info", "{asked}");
            assert!(
                wrong.is_some_and(|w| w.contains(asked) && w.contains("error, warn, info, debug, trace")),
                "{asked}"
            );
        }
    }

    #[test]
    fn a_misspelt_setting_is_found_by_its_name() {
        let given = ["INGEST_DB", "INGEST_BATCHMS", "INGEST_QUEUE", "PATH", "RUST_LOG", "INGEST_LOG"];
        assert_eq!(unknown(given.iter().map(|s| s.to_string())), ["INGEST_BATCHMS", "INGEST_LOG"]);
    }

    #[test]
    fn a_password_in_the_connection_string_is_refused() {
        let e = run(&[("INGEST_DB", "host=db password=oops")], &[("/run/secrets/sensors_ingest_db", "x")]).unwrap_err();
        assert!(e.contains("password"), "{e}");
    }
}
