use std::{
    collections::HashMap,
    fs,
    os::unix::fs::PermissionsExt,
    path::{Path, PathBuf},
};

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use uuid::Uuid;

#[derive(Clone, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct Assignment {
    pub camera_id: Uuid,
    pub desired_state: String,
    pub generation: u64,
    pub assigned: bool,
}

impl Assignment {
    pub fn wants_publication(&self) -> bool {
        self.assigned && self.desired_state == "RUNNING"
    }
}

#[derive(Serialize, Deserialize, Default)]
struct JournalFile {
    commands: HashMap<Uuid, String>,
}

pub struct CommandJournal {
    path: PathBuf,
    commands: HashMap<Uuid, String>,
}

impl CommandJournal {
    pub fn load(directory: &Path) -> Result<Self> {
        fs::create_dir_all(directory).context("create local state directory")?;
        fs::set_permissions(directory, fs::Permissions::from_mode(0o700))?;
        let path = directory.join("command-journal.json");
        let commands = if path.exists() {
            serde_json::from_slice::<JournalFile>(
                &fs::read(&path).context("read command journal")?,
            )?
            .commands
        } else {
            HashMap::new()
        };
        Ok(Self { path, commands })
    }

    pub fn last_state(&self, command_id: Uuid) -> Option<&str> {
        self.commands.get(&command_id).map(String::as_str)
    }

    pub fn record(&mut self, command_id: Uuid, state: &str) -> Result<()> {
        let previous = self.commands.clone();
        self.commands.insert(command_id, state.to_owned());
        if self.commands.len() > 4096 {
            if let Some(oldest) = self.commands.keys().next().copied() {
                self.commands.remove(&oldest);
            }
        }
        let result = (|| -> Result<()> {
            let temp = self.path.with_extension("json.tmp");
            fs::write(
                &temp,
                serde_json::to_vec(&JournalFile {
                    commands: self.commands.clone(),
                })?,
            )?;
            fs::set_permissions(&temp, fs::Permissions::from_mode(0o600))?;
            fs::File::open(&temp)?
                .sync_all()
                .context("sync command journal contents")?;
            fs::rename(temp, &self.path).context("atomically save command journal")?;
            fs::File::open(self.path.parent().expect("journal has a parent"))?
                .sync_all()
                .context("sync command journal directory")?;
            Ok(())
        })();
        if result.is_err() {
            self.commands = previous;
        }
        result
    }
}

pub fn reconcile_snapshot(
    assignments: Vec<Assignment>,
    max_seen: &mut HashMap<Uuid, u64>,
) -> Result<HashMap<Uuid, Assignment>> {
    let mut desired = HashMap::new();
    for assignment in assignments {
        anyhow::ensure!(
            assignment.generation > 0
                && ["RUNNING", "STOPPED"].contains(&assignment.desired_state.as_str()),
            "Agent Manager assignment has invalid state or generation"
        );
        if let Some(previous) = max_seen.get(&assignment.camera_id) {
            anyhow::ensure!(
                assignment.generation >= *previous,
                "Agent Manager sent stale assignment generation"
            );
        }
        max_seen.insert(assignment.camera_id, assignment.generation);
        desired.insert(assignment.camera_id, assignment);
    }
    Ok(desired)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn snapshots_fence_stale_generations_and_unassignment_tombstones() {
        let id = Uuid::new_v4();
        let mut seen = HashMap::from([(id, 7)]);
        let stale = Assignment {
            camera_id: id,
            desired_state: "RUNNING".into(),
            generation: 6,
            assigned: true,
        };
        assert!(reconcile_snapshot(vec![stale], &mut seen).is_err());
        let tombstone = Assignment {
            camera_id: id,
            desired_state: "STOPPED".into(),
            generation: 8,
            assigned: false,
        };
        let snapshot = reconcile_snapshot(vec![tombstone], &mut seen).unwrap();
        assert!(!snapshot[&id].wants_publication());
    }

    #[test]
    fn journal_keeps_idempotent_command_state_across_reload() {
        let directory = std::env::temp_dir().join(format!("cea-journal-{}", Uuid::new_v4()));
        let id = Uuid::new_v4();
        let mut journal = CommandJournal::load(&directory).unwrap();
        journal.record(id, "COMPLETED").unwrap();
        assert_eq!(
            CommandJournal::load(&directory).unwrap().last_state(id),
            Some("COMPLETED")
        );
        fs::remove_dir_all(directory).unwrap();
    }
}
