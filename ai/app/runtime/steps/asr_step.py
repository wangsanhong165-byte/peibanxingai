from app.runtime.pipeline import Step
from app.runtime.character_turn import CharacterTurn
from app.runtime.event import EventType
from app.interfaces.asr import ASRInterface


class ASRStep(Step):
    """Transcribe speech audio to text."""

    def __init__(self, asr_provider: ASRInterface):
        self.asr = asr_provider

    async def run(self, ctx: CharacterTurn) -> None:
        if ctx.event.type == EventType.SPEECH_RECEIVED:
            audio = ctx.event.payload.get("audio", b"")
            ctx.user_text = (await self.asr.transcribe(audio)).strip()
            if not ctx.user_text:
                ctx.fail(
                    "asr.empty_transcript",
                    "No speech was recognized from the recorded audio",
                    retryable=True,
                )
                return
            stream = getattr(ctx, "stream", None)
            if stream is not None:
                # Publish the transcript immediately: with live delivery the
                # reply text and audio arrive long before the turn ends, and the
                # frontend builds the user's bubble from this event.
                await stream.push_asr_result(ctx)
