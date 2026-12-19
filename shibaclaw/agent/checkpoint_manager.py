import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)

class CheckpointManager:
    """
    Manages checkpoints for long-running multi-step tasks.
    Saves and resumes the state of the agent loop (messages, iteration, etc.).
    """
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.checkpoints_dir = workspace / "memory" / "checkpoints"

    def _get_checkpoint_path(self, session_key: str) -> Path:
        cleaned = session_key.replace("..", "_")
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in cleaned)[:180]
        return self.checkpoints_dir / f"{safe or 'session'}.json"

    def save_checkpoint(
        self,
        session_key: str,
        messages: List[Dict[str, Any]],
        iteration: int,
        metadata: Dict[str, Any] | None = None,
    ) -> bool:
        """
        Saves the current state of the agent loop to a checkpoint file.
        """
        if not session_key:
            return False
        try:
            self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
            checkpoint_path = self._get_checkpoint_path(session_key)
            
            data = {
                "session_key": session_key,
                "iteration": iteration,
                # Drop thinking_blocks (assistant) and content_blocks on save and load:
                # they cannot be safely replayed once the prompt is rebuilt on resume.
                "messages": [
                    {
                        k: v
                        for k, v in m.items()
                        if k != "content_blocks"
                        and not (k == "thinking_blocks" and m.get("role") == "assistant")
                    }
                    if isinstance(m, dict)
                    else m
                    for m in messages
                ],
                "metadata": metadata or {},
            }
            
            # Write to temp file first, then atomic rename
            temp_path = checkpoint_path.with_suffix(".tmp")
            temp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_path.replace(checkpoint_path)
            
            logger.info("CheckpointManager: Saved checkpoint for session %s at iteration %d", session_key, iteration)
            return True
        except Exception as e:
            logger.error("CheckpointManager: Failed to save checkpoint for session %s: %s", session_key, e)
            return False

    def load_checkpoint(self, session_key: str) -> Tuple[List[Dict[str, Any]], int, Dict[str, Any]] | None:
        """
        Loads the state of the agent loop from a checkpoint file if it exists.
        """
        if not session_key:
            return None
        checkpoint_path = self._get_checkpoint_path(session_key)
        if not checkpoint_path.is_file():
            return None
        try:
            data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            messages = data.get("messages", [])
            if not isinstance(messages, list):
                return None
            messages = [message for message in messages if isinstance(message, dict)]
            if not messages:
                return None
            if messages[0].get("role") != "system":
                return None
            for message in messages:
                message.pop("content_blocks", None)
                if message.get("role") == "assistant":
                    message.pop("thinking_blocks", None)
            iteration = data.get("iteration", 0)
            if not isinstance(iteration, int):
                iteration = 0
            metadata = data.get("metadata", {})
            if not isinstance(metadata, dict):
                metadata = {}
            logger.info(
                "CheckpointManager: Loaded checkpoint for session %s at iteration %d",
                session_key,
                iteration,
            )
            return messages, iteration, metadata
        except Exception as e:
            logger.error("CheckpointManager: Failed to load checkpoint for session %s: %s", session_key, e)
            return None

    def delete_checkpoint(self, session_key: str) -> bool:
        """
        Deletes the checkpoint file for a session.
        """
        if not session_key:
            return False
        checkpoint_path = self._get_checkpoint_path(session_key)
        if checkpoint_path.is_file():
            try:
                checkpoint_path.unlink()
                logger.info("CheckpointManager: Deleted checkpoint for session %s", session_key)
                return True
            except Exception as e:
                logger.error("CheckpointManager: Failed to delete checkpoint for session %s: %s", session_key, e)
        return False

class TaskCheckpointManager:
    """
    Manages checkpoints for specific long-running multi-step tasks,
    allowing them to be resumed from the last successful step.
    """
    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.checkpoints_dir = workspace / "memory" / "task_checkpoints"

    def _get_checkpoint_path(self, task_id: str) -> Path:
        return self.checkpoints_dir / f"{task_id}.json"

    def save_task_checkpoint(self, task_id: str, current_step: str, state: Dict[str, Any]) -> bool:
        if not task_id:
            return False
        try:
            self.checkpoints_dir.mkdir(parents=True, exist_ok=True)
            checkpoint_path = self._get_checkpoint_path(task_id)
            
            data = {
                "task_id": task_id,
                "current_step": current_step,
                "state": state,
            }
            
            temp_path = checkpoint_path.with_suffix(".tmp")
            temp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_path.replace(checkpoint_path)
            
            logger.info("TaskCheckpointManager: Saved checkpoint for task %s at step %s", task_id, current_step)
            return True
        except Exception as e:
            logger.error("TaskCheckpointManager: Failed to save checkpoint for task %s: %s", task_id, e)
            return False

    def load_task_checkpoint(self, task_id: str) -> Dict[str, Any] | None:
        if not task_id:
            return None
        checkpoint_path = self._get_checkpoint_path(task_id)
        if not checkpoint_path.is_file():
            return None
        try:
            data = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            logger.info("TaskCheckpointManager: Loaded checkpoint for task %s at step %s", task_id, data.get("current_step"))
            return data
        except Exception as e:
            logger.error("TaskCheckpointManager: Failed to load checkpoint for task %s: %s", task_id, e)
            return None
