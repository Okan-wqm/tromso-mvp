//! The ingest service binary: settings from the environment (`env.rs`), JSON logs to stdout, SIGTERM or SIGINT stop
//! it cleanly (queue committed and acknowledged, then DISCONNECT; the broker keeps the session).

use sensors_ingest::{env, supervisor};
use tokio::sync::watch;

#[tokio::main]
async fn main() -> std::process::ExitCode {
    let asked = std::env::var("RUST_LOG").ok();
    let (level, wrong) = env::log_level(asked.as_deref());
    tracing_subscriber::fmt().json().with_env_filter(tracing_subscriber::EnvFilter::new(level)).init();
    if let Some(wrong) = wrong {
        tracing::error!(error = %wrong, "log level not known");
    }
    for name in env::unknown(std::env::vars_os().filter_map(|(name, _)| name.into_string().ok())) {
        tracing::warn!(name = %name, "no setting of the ingest has this name: it changes nothing (src/env.rs has the list)");
    }
    let opts = match env::options(|k| std::env::var(k).ok(), |p| std::fs::read_to_string(p)) {
        Ok(o) => o,
        Err(e) => {
            tracing::error!(error = %e, "settings refused");
            return std::process::ExitCode::from(2);
        }
    };
    // what runs, as it was understood: the bench prints its figures with this line (bench/run.sh)
    tracing::info!(
        batch_ms = opts.settings.batch_ms,
        batch_max = opts.settings.batch_max,
        batch_bytes = opts.settings.batch_bytes,
        queue = opts.queue_capacity,
        queue_bytes = opts.queue_bytes,
        log = level,
        "settings"
    );
    let (stop, stop_rx) = watch::channel(false);
    tokio::spawn(async move {
        wait_for_signal().await;
        tracing::info!("stop requested: committing and acknowledging what is queued");
        let _ = stop.send(true);
    });
    match supervisor::run(opts, stop_rx).await {
        Ok(()) => std::process::ExitCode::SUCCESS,
        Err(e) => {
            tracing::error!(error = %e, "ingest failed");
            std::process::ExitCode::FAILURE
        }
    }
}

#[cfg(unix)]
async fn wait_for_signal() {
    use tokio::signal::unix::{SignalKind, signal};
    match (signal(SignalKind::terminate()), signal(SignalKind::interrupt())) {
        (Ok(mut t), Ok(mut i)) => {
            tokio::select! {
                _ = t.recv() => {}
                _ = i.recv() => {}
            }
        }
        _ => {
            let _ = tokio::signal::ctrl_c().await;
        }
    }
}

#[cfg(not(unix))]
async fn wait_for_signal() {
    let _ = tokio::signal::ctrl_c().await;
}
