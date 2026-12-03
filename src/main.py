"""FastAPI application exposing WebSocket endpoints for the quiz game."""

import logging
import string

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from quiz_common.models import Question, Quiz

from models import Player, Players, Results

logger = logging.getLogger(__name__)

app = FastAPI()
app.state.players = Players()
app.state.results = Results()
app.state.in_progress = False
app.state.question_in_progress = False

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s.%(msecs)03d|%(message)s",
    datefmt="%H:%M:%S",
)


def correct_answer(question: Question) -> list[bool]:
    """Extract the correct answer from a question dictionary."""
    return [opt.correct for opt in question.options]


def correct_answer_letter(question: Question) -> str:
    """Extract the correct answer from a question dictionary."""
    correct_answer_string = ""
    for letter, opt in zip(string.ascii_letters, question.options, strict=False):
        if opt.correct:
            correct_answer_string += letter
    return correct_answer_string


def answer_in_letters(answer: list[bool]) -> str:
    """Transfrom answer from list of bools into letter of alphabet."""
    answer_in_letters = ""
    for i, pos in zip(answer, range(len(answer)), strict=False):
        if i:
            answer_in_letters += chr(pos + 97)
    return answer_in_letters


@app.websocket("/connect/{player_name}")
async def connect(ws: WebSocket, player_name: str) -> None:
    """Handle a player's WebSocket connection for participating in the quiz."""
    await ws.accept()

    quiz = getattr(app.state, "quiz", None)
    if quiz is None:
        await ws.close(reason="Quiz not started yet")
        return

    if player_name in app.state.players.names():
        await ws.send_json({"text": "This nick already exists. Connect again and choose new one."})
        await ws.close(reason="Connection closed - incorrect name")
        return

    player = Player(websocket=ws, name=player_name)
    app.state.players.add(player)

    await ws.send_json({"text": quiz.name})
    await ws.send_json({"text": "Check your name on the screen!"})

    logger.info("Player connects: %s", player_name)
    await app.state.admin.send_json(
        {"text": f"{len(app.state.players)}. player {player_name} connected"}
    )

    try:
        while True:
            data = await ws.receive_json()
            logger.info("Client %s sent: %s", player_name, data)

            if player.is_allowed_answer:
                await player.send(
                    {"type": "repeat", "text": answer_in_letters(data["answer"])}
                )
                player.block_answer()
                app.state.results.check_answer(
                    player,
                    data["answer"],
                    app.state.quiz.current_question,
                    app.state.correct_answer,
                )

    except WebSocketDisconnect:
        logger.info("Player disconnects: %s", player_name)
        app.state.players.remove(player)
        if app.state.in_progress:
            await app.state.admin.send_json({"text": f"Player {player_name} disconnected"})


@app.websocket("/admin")
async def admin(ws: WebSocket) -> None:
    """Admin interface to control the quiz flow and proceeding through questions."""
    await ws.accept()
    quiz_data = await ws.receive_json()
    app.state.quiz = Quiz(**quiz_data)
    app.state.in_progress = True

    app.state.admin = ws

    logger.info(
        "Quiz server started running quiz: %s",
        app.state.quiz.name,
    )
    await ws.send_json({"text": f'Admin for the quiz "{app.state.quiz.name}"'})

    try:
        while True:
            message = await ws.receive_json()
            logger.info("Admin sent: %s", message)
            if message.get("type") != "next_step":
                continue

            if app.state.question_in_progress:
                app.state.players.block_players()
                await ws.send_json(
                    {
                        "type": "question_result",
                        "correct_answer": app.state.correct_answer_letter,
                    }
                )
                await app.state.players.send_question_results(
                    app.state.results,
                    app.state.quiz.current_question,
                    app.state.correct_answer_letter,
                )
                app.state.question_in_progress = False
                continue

            try:
                question = next(app.state.quiz)
                app.state.correct_answer = correct_answer(question)
                app.state.correct_answer_letter = correct_answer_letter(question)
            except StopIteration:
                await ws.send_json(
                    {
                        "type": "final_scores",
                        "scores": app.state.results.final_scores(
                            app.state.players.names(),
                        ),
                    }
                )
                await app.state.players.send_final_results(app.state.results)
                app.state.results.remove_results()

                msg = "Quiz ended"
                app.state.in_progress = False
                await app.state.players.close_connection(msg)
                await ws.close(reason=msg)
                return

            logger.info("Next question")
            app.state.question_in_progress = True
            app.state.players.unblock_players()
            await app.state.players.send(question.ask())
            await ws.send_json(question.ask())
    except WebSocketDisconnect:
        logger.info("Admin disconnected")
