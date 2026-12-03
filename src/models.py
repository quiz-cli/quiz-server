"""Domain models for players connected to the quiz server and their results."""

import logging
from typing import ClassVar

from fastapi import WebSocket
from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)


class Player:
    """A connected quiz participant backed by a WebSocket."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    websocket: WebSocket
    name: str
    allowed_answer: bool = False

    def __init__(self, websocket: WebSocket, name: str) -> None:
        self.websocket = websocket
        self.name = name
        self.allowed_answer = False

    async def send(self, data: dict) -> None:
        """Send a JSON-serializable payload to the player."""
        try:
            await self.websocket.send_json(data)
        except RuntimeError:
            logger.info(
                "Player unreachable, cannot send data: %s",
                self.name,
            )

    async def close_connection(self, msg: str) -> None:
        """Close the player's WebSocket connection with a reason."""
        try:
            await self.websocket.close(reason=msg)
        except RuntimeError:
            logger.info(
                "Player unreachable, cannot close the connection: %s",
                self.name,
            )

    @property
    def is_allowed_answer(self) -> bool:
        """Return whether the player is currently allowed to answer."""
        return self.allowed_answer

    def block_answer(self) -> None:
        """Disallow the player from submitting another answer."""
        self.allowed_answer = False

    def allow_answer(self) -> None:
        """Allow the player to submit an answer."""
        self.allowed_answer = True


class Players:
    """A collection of connected players."""

    _players: ClassVar[list[Player]] = []

    def add(self, player: Player) -> None:
        """Register a newly connected player."""
        self._players.append(player)

    def remove(self, player: Player) -> None:
        """Unregister a disconnected player."""
        self._players.remove(player)

    def unblock_players(self) -> None:
        """Allow all players to answer the current question."""
        for player in self._players:
            player.allow_answer()

    def block_players(self) -> None:
        """Disallow all players from answering the current question."""
        for player in self._players:
            player.block_answer()

    def __len__(self) -> int:
        """Return the number of currently connected players."""
        return len(self._players)

    def names(self) -> list[str]:
        """Return names of players."""
        return [player.name for player in self._players]

    async def send(self, data: dict) -> None:
        """Broadcast a message to all connected players."""
        for player in self._players:
            await player.send(data)

    async def send_final_results(self, results: "Results") -> None:
        """Send each connected player their personal final quiz results."""
        for player in self._players:
            await player.send(
                {
                    "type": "final_results",
                    "correct_count": results.correct_count_for_player(player.name),
                    "results": results.for_player(player.name),
                }
            )

    async def send_question_results(
        self,
        results: "Results",
        question_number: int,
        correct_answer: str,
    ) -> None:
        """Send each player their result for one completed question."""
        for player in self._players:
            await player.send(
                {
                    "type": "question_result",
                    "correct_answer": correct_answer,
                    "correct": results.for_player_question(
                        player.name,
                        question_number,
                    ),
                }
            )

    async def close_connection(self, msg: str) -> None:
        """Disconnect all players with the given reason."""
        for player in self._players.copy():
            await player.close_connection(msg)


class Results:
    """Store and expose answers submitted by players."""

    _results: ClassVar[list[dict]] = []

    def check_answer(
        self,
        player: Player,
        answer: str,
        question_number: int,
        correct_answer: str,
    ) -> None:
        """Record a player's answer for a question."""
        correct = set(answer.lower().strip()) == set(correct_answer)
        self._results.append(
            {
                "player": player.name,
                "question_number": question_number,
                "answer": answer,
                "correct": correct,
            }
        )

    def as_list(self) -> list[dict]:
        """Return the JSON-serializable representation."""
        return self._results

    def for_player(self, player_name: str) -> list[dict]:
        """Return all recorded results for a specific player."""
        return [
            {
                "question_number": result["question_number"],
                "answer": result["answer"],
                "correct": result["correct"],
            }
            for result in self._results
            if result["player"] == player_name
        ]

    def for_player_question(
        self,
        player_name: str,
        question_number: int,
    ) -> bool | None:
        """Return a player's correctness for one question or None without an answer."""
        for result in self._results:
            if result["player"] == player_name and result["question_number"] == question_number:
                return result["correct"]
        return None

    def correct_count_for_player(self, player_name: str) -> int:
        """Return the number of correct answers submitted by a player."""
        return sum(result["correct"] for result in self._results if result["player"] == player_name)

    def final_scores(self, player_names: list[str]) -> list[dict]:
        """Return player scores ordered from highest to lowest."""
        return [
            {
                "player": player_name,
                "correct_count": self.correct_count_for_player(player_name),
            }
            for player_name in player_names
        ]

    def remove_results(self) -> None:
        """Reset the results to an empty dictionary."""
        self._results.clear()
