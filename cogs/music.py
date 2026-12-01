"""
cogs/music.py - Simple music cog (slash + prefix) - LAVALINK version

Install:
    pip install -U "discord.py[voice]" "wavelink>=3.4.1" python-dotenv

A Lavalink server (v4) is required. Put this in your .env file:
    LAVALINK_URI=http://127.0.0.1:2333
    LAVALINK_PASSWORD=your_password

Commands (prefix + slash):
    join, leave, play, pause, resume, skip, stop, queue, nowplaying,
    volume, loop, shuffle, remove, clearqueue, 247, testtone, vcdebug

/247 (needs Manage Server): toggles 24/7 mode. In 24/7 mode the bot never leaves the
voice channel (no idle timeout, no "everyone left" leave), rejoins if it gets
disconnected, and rejoins automatically after a bot restart. The settings are saved
in 247.json. /leave turns 24/7 mode off and leaves.

VOICE CHANNEL STATUS: while a song plays, it is shown as the voice channel's status
(the small text under the channel name), like:
    🎵 Playing: Ghum (Official) • Odd Signature
It is updated for EVERY song, and cleared when the queue ends or the bot leaves.
The bot needs the "Set Voice Channel Status" permission in that voice channel (Manage Channels
also works). Without it the music still plays, the status is just skipped.
If a status update fails, the reason is printed in the console as "[music] status ...".

IMPORTANT (main bot file) - without these intents the bot can NOT see who is in a VC:
    intents = discord.Intents.default()
    intents.message_content = True
    intents.voice_states = True
    intents.members = True      # also enable "Server Members Intent" in the Developer Portal
    bot = commands.Bot(command_prefix="?", intents=intents)
"""

import asyncio
import json
import os
import random
import re
import time
import traceback
from dataclasses import dataclass
from typing import Literal, Optional

import discord
import wavelink
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

EMBED_COLOR = 0xFFFFFF  # white. Change this one value to recolor every music embed
IDLE_TIMEOUT = 300  # seconds with an empty queue before the bot leaves
MAX_PLAYLIST = 300  # max songs added from one playlist link

LAVALINK_URI = os.getenv("LAVALINK_URI", "http://127.0.0.1:2333")
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD", "youshallnotpass")

LIKES_FILE = "likes.json"
STAY_FILE = "247.json"  # remembers which voice channel the bot must stay in (per server)

URL_RE = re.compile(r"^https?://", re.IGNORECASE)

# Voice channel status look: "🎵 Playing: <title> • <artist>"
STATUS_PREFIX = "🎵 Playing: "

# Button labels. They use plain text symbols (not colored emojis) so they stay
# white on Discord's light-grey buttons. Change them here if you want a different look.
LABEL_PAUSE = "❚❚  Pause"
LABEL_RESUME = "▶  Resume"
LABEL_SKIP = "❯❯  Skip"
LABEL_SHUFFLE = "⇄  Shuffle"
LABEL_STOP = "■  Stop"
LABEL_LIKE = "♡  Like"


# ----------------------------------------------------------------- helpers
def fmt_time(seconds) -> str:
    if not seconds:
        return "LIVE"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def clean_title(title: str, limit: int = 60) -> str:
    title = title.replace("[", "(").replace("]", ")")
    return title if len(title) <= limit else title[: limit - 1] + "…"


def make_embed(text: str, title: Optional[str] = None) -> discord.Embed:
    return discord.Embed(title=title, description=text, color=EMBED_COLOR)


async def wait_connected(vc, timeout: float = 10.0) -> bool:
    """wavelink's player is only 'connected' after Discord's voice-server
    update reaches Lavalink. Checking too early made the bot leave instantly."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if getattr(vc, "connected", False):
            return True
        await asyncio.sleep(0.25)
    return bool(getattr(vc, "connected", False))


@dataclass
class Track:
    title: str
    url: str
    duration: Optional[int]
    thumbnail: Optional[str]
    requester: discord.abc.User
    playable: wavelink.Playable
    artist: Optional[str] = None
    from_playlist: bool = False


def make_track(playable: wavelink.Playable, query: str, requester) -> Track:
    url = playable.uri
    if not url:
        if playable.source == "youtube" and playable.identifier:
            url = f"https://www.youtube.com/watch?v={playable.identifier}"
        else:
            url = query
    artist = playable.author
    if artist:
        artist = artist.replace(" - Topic", "").strip()
    duration = None if playable.is_stream else int(playable.length // 1000)
    return Track(
        title=playable.title or "Unknown",
        url=url,
        duration=duration,
        thumbnail=playable.artwork,
        requester=requester,
        playable=playable,
        artist=artist,
    )


def status_text(track: Track) -> str:
    """Text shown as the voice channel status: '🎵 Playing: Title • Artist'"""
    text = f"{STATUS_PREFIX}{track.title.strip()}"
    if track.artist:
        text += f" • {track.artist}"
    return text[:500]  # Discord's status limit is 500 characters


def now_playing_embed(track: Track) -> discord.Embed:
    lines = [f"[{clean_title(track.title, 90)}]({track.url})"]
    if track.artist:
        lines.append(track.artist)
    lines.append(f"`{fmt_time(track.duration)}` • {track.requester.mention}")
    embed = discord.Embed(
        title="Now Playing",
        description="\n".join(lines),
        color=EMBED_COLOR,
    )
    if track.thumbnail:
        embed.set_thumbnail(url=track.thumbnail)
    return embed


def enqueued_embed(track: Track, position: int) -> discord.Embed:
    embed = discord.Embed(
        title="Added to Queue",
        description=f"[{clean_title(track.title, 90)}]({track.url})",
        color=EMBED_COLOR,
    )
    embed.set_footer(
        text=f"{fmt_time(track.duration)} • {track.requester.name} • #{position}"
    )
    if track.thumbnail:
        embed.set_thumbnail(url=track.thumbnail)
    return embed


def playlist_embed(name: str, count: int, first: Track) -> discord.Embed:
    embed = discord.Embed(
        title="Playlist Added",
        description=f"**{count}** songs from **{clean_title(name, 90)}**",
        color=EMBED_COLOR,
    )
    embed.set_footer(text=f"Requested by {first.requester.name}")
    if first.thumbnail:
        embed.set_thumbnail(url=first.thumbnail)
    return embed


def save_like(user_id: int, track: Track) -> bool:
    """Saves the song in likes.json. Returns False if it was already liked."""
    try:
        with open(LIKES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    songs = data.setdefault(str(user_id), [])
    if any(s.get("url") == track.url for s in songs):
        return False
    songs.append({"title": track.title, "url": track.url})
    with open(LIKES_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return True


def load_stay() -> dict:
    """247.json -> {"guild_id": voice_channel_id}"""
    try:
        with open(STAY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_stay(data: dict):
    try:
        with open(STAY_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        traceback.print_exc()


# ------------------------------------------------------------ buttons
class NowPlayingView(discord.ui.View):
    """Pause / Resume, Skip, Shuffle, Stop, Like  (all light-grey buttons)"""

    def __init__(self, player: "GuildPlayer", track: Track):
        super().__init__(timeout=None)
        self.player = player
        self.track = track
        # if the song is already paused (e.g. /nowplaying), show the resume label
        vc = player.guild.voice_client
        if vc is not None and getattr(vc, "paused", False):
            self.pause_button.label = LABEL_RESUME

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        vc = interaction.guild.voice_client if interaction.guild else None
        user_channel = None
        if vc is not None:
            user_channel = await self.player.cog.get_user_channel(interaction.guild, interaction.user)
        if vc is None or user_channel is None or user_channel.id != vc.channel.id:
            await interaction.response.send_message(
                "Stay in the same voice channel as me.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label=LABEL_PAUSE, style=discord.ButtonStyle.secondary)
    async def pause_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc: wavelink.Player = self.player.guild.voice_client
        if vc is None:
            return await interaction.response.defer()
        if vc.paused:
            await vc.pause(False)
            button.label = LABEL_PAUSE
        elif vc.playing:
            await vc.pause(True)
            button.label = LABEL_RESUME
        await interaction.response.edit_message(view=self)

    @discord.ui.button(label=LABEL_SKIP, style=discord.ButtonStyle.secondary)
    async def skip_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        vc: wavelink.Player = self.player.guild.voice_client
        if vc is not None and vc.playing:
            self.player.skipped = True
            await vc.skip(force=True)

    @discord.ui.button(label=LABEL_SHUFFLE, style=discord.ButtonStyle.secondary)
    async def shuffle_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if len(self.player.queue) < 2:
            return await interaction.response.send_message(
                "Not enough songs to shuffle.", ephemeral=True)
        random.shuffle(self.player.queue)
        await interaction.response.send_message("Queue shuffled.", ephemeral=True)

    @discord.ui.button(label=LABEL_STOP, style=discord.ButtonStyle.secondary)
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        p = self.player
        p.queue.clear()
        p.loop_mode = "off"
        p.skipped = True
        vc: wavelink.Player = p.guild.voice_client
        if vc is not None and vc.playing:
            await vc.skip(force=True)

    @discord.ui.button(label=LABEL_LIKE, style=discord.ButtonStyle.secondary)
    async def like_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if save_like(interaction.user.id, self.track):
            await interaction.response.send_message(
                f"Saved **{clean_title(self.track.title)}** to your liked songs.", ephemeral=True)
        else:
            await interaction.response.send_message(
                "This song is already in your liked songs.", ephemeral=True)


# ------------------------------------------------------------ guild player
class GuildPlayer:
    def __init__(self, cog: "Music", guild: discord.Guild, channel):
        self.cog = cog
        self.guild = guild
        self.channel = channel
        self.queue: list[Track] = []
        self.current: Optional[Track] = None
        self.loop_mode = "off"  # off | track | queue
        self.volume = 0.5
        self.skipped = False
        self.skipped_count = 0
        self.error_text = ""
        self.np_message: Optional[discord.Message] = None
        self.next = asyncio.Event()
        self.wakeup = asyncio.Event()
        self.task = asyncio.create_task(self.run())

    def add(self, track: Track):
        self.queue.append(track)
        self.wakeup.set()

    def add_many(self, tracks: list[Track]):
        self.queue.extend(tracks)
        self.wakeup.set()

    async def send(self, **kwargs) -> Optional[discord.Message]:
        try:
            return await self.channel.send(**kwargs)
        except Exception:
            traceback.print_exc()
            return None

    async def delete_np(self):
        msg, self.np_message = self.np_message, None
        if msg:
            try:
                await msg.delete()
            except discord.HTTPException:
                pass

    async def play_track(self, vc: wavelink.Player, track: Track):
        self.current = track
        self.skipped = False
        self.error_text = ""
        self.next.clear()

        if not await wait_connected(vc):
            raise RuntimeError("Voice connection to Lavalink is not ready.")

        started = time.monotonic()
        await vc.play(track.playable, volume=int(self.volume * 100))

        # shows "🎵 Playing: Title • Artist" under the voice channel name.
        # Runs in the background so a slow/rate-limited status update can
        # never delay the song or the "Now Playing" message.
        self.cog.update_status(vc.channel, status_text(track))

        await self.delete_np()
        try:
            self.np_message = await self.send(
                embed=now_playing_embed(track),
                view=NowPlayingView(self, track),
            )
        except Exception:
            traceback.print_exc()

        await self.next.wait()
        await self.delete_np()

        # song died instantly -> bad stream / Lavalink problem
        if not self.skipped and time.monotonic() - started < 2:
            err_text = self.error_text[-500:]
            print(f"[music] '{track.title}' ended in <2s")
            print(f"[music] log:\n{err_text}")
            if track.from_playlist:
                self.skipped_count += 1
            else:
                await self.send(embed=make_embed(
                    f"The song ended immediately. Error:\n```\n{err_text or 'no log available'}\n```"))

        # loop handling
        if self.loop_mode == "track" and not self.skipped:
            self.queue.insert(0, track)
        elif self.loop_mode == "queue":
            self.queue.append(track)

    async def run(self):
        try:
            while True:
                vc = self.guild.voice_client
                if vc is None:
                    break

                if not self.queue:
                    self.current = None
                    self.wakeup.clear()
                    self.cog.update_status(vc.channel, "")
                    if self.cog.is_247(self.guild.id):
                        # 24/7 mode: never leave, just wait for the next song
                        await self.wakeup.wait()
                    else:
                        try:
                            await asyncio.wait_for(self.wakeup.wait(), timeout=IDLE_TIMEOUT)
                        except asyncio.TimeoutError:
                            await self.send(embed=make_embed("No songs in the queue, so I left the voice channel."))
                            break
                    continue

                track = self.queue.pop(0)
                try:
                    await self.play_track(vc, track)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    traceback.print_exc()
                    await self.send(embed=make_embed(
                        f"Could not play **{clean_title(track.title)}**: `{str(e)[:200]}`"))
                    await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception:
            traceback.print_exc()
        await self.cog.destroy(self.guild)


# --------------------------------------------------------------------- cog
class Music(commands.Cog):
    """Music commands"""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.players: dict[int, GuildPlayer] = {}
        self._node_task: Optional[asyncio.Task] = None
        self.last_vc_error = ""  # last reason why a user's voice channel was not found
        self.stay: dict = load_stay()  # 24/7 mode: {"guild_id": voice_channel_id}
        self._rejoining: set[int] = set()
        self._bg: set[asyncio.Task] = set()
        self._closing = False
        self._status_warned: set[int] = set()  # servers where we already warned about the missing permission
        self._status_wanted: dict[int, str] = {}  # channel_id -> the status text we want right now
        self._status_busy: set[int] = set()  # channel_ids with a status update running
        self._status_last: dict[int, tuple[str, float]] = {}  # channel_id -> (text, time it was set)

    async def cog_check(self, ctx: commands.Context) -> bool:
        return ctx.guild is not None

    async def cog_load(self):
        if not self.bot.intents.voice_states:
            print("=" * 70)
            print("[music] ERROR: intents.voice_states is OFF in your main bot file!")
            print("[music] The bot cannot see who is in a voice channel.")
            print("[music] Add:  intents.voice_states = True  (and intents.members = True)")
            print("=" * 70)
        if not self.bot.intents.members:
            print("[music] WARNING: intents.members is OFF - enable it too "
                  "(and 'Server Members Intent' in the Developer Portal).")
        self._node_task = asyncio.create_task(self.connect_node())

    async def cog_unload(self):
        self._closing = True
        if self._node_task:
            self._node_task.cancel()
        for task in list(self._bg):
            task.cancel()
        for guild_id in list(self.players):
            guild = self.bot.get_guild(guild_id)
            if guild:
                await self.destroy(guild)
        try:
            await wavelink.Pool.close()
        except Exception:
            pass

    # ---------------------------------------------------------- lavalink
    async def connect_node(self):
        await self.bot.wait_until_ready()
        if wavelink.Pool.nodes:
            return
        node = wavelink.Node(uri=LAVALINK_URI, password=LAVALINK_PASSWORD)
        try:
            await wavelink.Pool.connect(nodes=[node], client=self.bot, cache_capacity=100)
        except Exception as e:
            print(f"[music] Could not connect to Lavalink ({LAVALINK_URI}): {e}")

    @commands.Cog.listener()
    async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload):
        print(f"[music] Lavalink node connected: {payload.node.identifier} (resumed={payload.resumed})")
        # 24/7 mode: go back to the saved voice channels (after a restart / node reconnect)
        for guild_id in list(self.stay):
            if str(guild_id).isdigit():
                self._spawn(self.rejoin_247(int(guild_id), delay=1.0))

    @commands.Cog.listener()
    async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload):
        """Lavalink says a song really started -> make sure the status shows it."""
        if payload.player is None or payload.player.guild is None:
            return
        player = self.players.get(payload.player.guild.id)
        channel = getattr(payload.player, "channel", None)
        if player and player.current and channel is not None:
            self.update_status(channel, status_text(player.current))

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload):
        if payload.player is None or payload.player.guild is None:
            return
        player = self.players.get(payload.player.guild.id)
        if player:
            player.next.set()

    @commands.Cog.listener()
    async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload):
        if payload.player is None or payload.player.guild is None:
            return
        player = self.players.get(payload.player.guild.id)
        if player:
            exc = payload.exception or {}
            player.error_text = f"{exc.get('message', '')} {exc.get('cause', '')}".strip()
            player.next.set()

    @commands.Cog.listener()
    async def on_wavelink_track_stuck(self, payload: wavelink.TrackStuckEventPayload):
        if payload.player is None or payload.player.guild is None:
            return
        player = self.players.get(payload.player.guild.id)
        if player:
            player.error_text = "The track got stuck."
            player.next.set()

    # ---------------------------------------------------------- voice channel status
    def update_status(self, channel, text: str):
        """Non-blocking: asks for `text` to be shown as the voice channel status
        ("" clears it). Only the NEWEST wanted text is ever sent, so skipping
        quickly through songs can never leave an old song name behind."""
        if channel is None or not isinstance(channel, discord.VoiceChannel):
            return
        self._status_wanted[channel.id] = (text or "")[:500]
        if channel.id not in self._status_busy:
            self._status_busy.add(channel.id)
            self._spawn(self._status_worker(channel))

    async def _status_worker(self, channel: discord.VoiceChannel):
        try:
            while not self._closing:
                text = self._status_wanted.get(channel.id)
                if text is None:
                    return

                last = self._status_last.get(channel.id)
                if last and last[0] == text and time.monotonic() - last[1] < 10:
                    # the same text was just sent (play_track + track_start both ask)
                    if self._status_wanted.get(channel.id) == text:
                        self._status_wanted.pop(channel.id, None)
                        return
                    continue

                ok = await self.set_vc_status(channel, text)
                if ok:
                    self._status_last[channel.id] = (text, time.monotonic())

                # a newer text arrived while we were sending -> loop again
                if self._status_wanted.get(channel.id) == text:
                    self._status_wanted.pop(channel.id, None)
                    return
        finally:
            self._status_busy.discard(channel.id)

    async def set_vc_status(self, channel, text: str) -> bool:
        """Sends the status to Discord (3 tries). Returns True on success. Never raises."""
        if channel is None or not isinstance(channel, discord.VoiceChannel):
            return False
        text = (text or "")[:500]

        for attempt in range(1, 4):
            try:
                await self.bot.http.request(
                    discord.http.Route("PUT", "/channels/{channel_id}/voice-status",
                                       channel_id=channel.id),
                    json={"status": text},
                )
                print(f"[music] status set in #{channel.name}: {text!r}")
                return True
            except discord.Forbidden:
                if channel.guild.id not in self._status_warned:
                    self._status_warned.add(channel.guild.id)
                    print(f"[music] status: cannot set it in {channel.guild.name} - "
                          f"give the bot the 'Set Voice Channel Status' permission.")
                return False
            except discord.HTTPException as e:
                print(f"[music] status: attempt {attempt}/3 failed "
                      f"(HTTP {e.status}, code {e.code}): {e.text}")
                await asyncio.sleep(2 * attempt)
            except Exception as e:
                print(f"[music] status: failed: {type(e).__name__}: {e}")
                return False
        return False

    # ---------------------------------------------------------- 24/7 helpers
    def is_247(self, guild_id: int) -> bool:
        return str(guild_id) in self.stay

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        return task

    async def rejoin_247(self, guild_id: int, delay: float = 3.0):
        """Joins the saved 24/7 voice channel again (retries a few times)."""
        if guild_id in self._rejoining:
            return
        self._rejoining.add(guild_id)
        try:
            await asyncio.sleep(delay)
            for attempt in range(5):
                if self._closing or not self.is_247(guild_id):
                    return
                guild = self.bot.get_guild(guild_id)
                if guild is None:
                    return

                vc = guild.voice_client
                if vc is not None:
                    if getattr(vc, "connected", False):
                        return  # already in a voice channel
                    try:
                        await vc.disconnect(force=True)  # dead leftover client
                    except Exception:
                        pass

                channel = guild.get_channel(int(self.stay[str(guild_id)]))
                if channel is None:
                    print(f"[music] 24/7: saved voice channel for guild {guild_id} no longer exists.")
                    return
                perms = channel.permissions_for(guild.me)
                if not (perms.connect and perms.speak):
                    print(f"[music] 24/7: no Connect/Speak permission in {channel} ({guild.name}).")
                    return

                try:
                    vc = await channel.connect(cls=wavelink.Player, self_deaf=True)
                    if await wait_connected(vc):
                        print(f"[music] 24/7: joined {channel} in {guild.name}")
                        return
                    await vc.disconnect()
                except Exception as e:
                    print(f"[music] 24/7: join failed in {guild.name}: {type(e).__name__}: {e}")

                await asyncio.sleep(5 * (attempt + 1))
        finally:
            self._rejoining.discard(guild_id)

    # ---------------------------------------------------------- internals
    async def extract(self, query: str) -> tuple[list[wavelink.Playable], Optional[str]]:
        """Returns (tracks, playlist_name). playlist_name is None for a single song."""
        if not wavelink.Pool.nodes:
            raise ValueError("Not connected to the Lavalink server.")
        try:
            results = await wavelink.Playable.search(query)
        except Exception as e:
            raise ValueError(f"Search failed: {str(e)[:150]}")
        if not results:
            raise ValueError("Nothing found.")
        if isinstance(results, wavelink.Playlist):
            tracks = list(results.tracks)[:MAX_PLAYLIST]
            if not tracks:
                raise ValueError("The playlist is empty.")
            return tracks, (results.name or "Playlist")
        return [results[0]], None

    async def destroy(self, guild: discord.Guild):
        player = self.players.pop(guild.id, None)
        if player:
            await player.delete_np()
            if player.task is not asyncio.current_task():
                player.task.cancel()
        vc = guild.voice_client
        if vc:
            if getattr(vc, "channel", None) is not None:
                # clear the status right now (not in the background), the bot is leaving
                self._status_wanted.pop(vc.channel.id, None)
                await self.set_vc_status(vc.channel, "")
                self._status_last.pop(vc.channel.id, None)
            try:
                await vc.disconnect()
            except Exception:
                pass

    def queue_embed(self, player: Optional[GuildPlayer]) -> Optional[discord.Embed]:
        if player is None or (player.current is None and not player.queue):
            return None
        embed = discord.Embed(title="Queue", color=EMBED_COLOR)
        if player.current:
            embed.add_field(
                name="Now playing",
                value=f"[{clean_title(player.current.title)}]({player.current.url}) "
                      f"• `{fmt_time(player.current.duration)}`",
                inline=False,
            )
        if player.queue:
            lines = [
                f"`{i}.` [{clean_title(t.title)}]({t.url}) • `{fmt_time(t.duration)}` • {t.requester.mention}"
                for i, t in enumerate(player.queue[:10], 1)
            ]
            if len(player.queue) > 10:
                lines.append(f"... and **{len(player.queue) - 10}** more songs")
            embed.add_field(name="Up next", value="\n".join(lines), inline=False)
        embed.set_footer(text=f"Loop: {player.loop_mode} • Volume: {int(player.volume * 100)}%")
        return embed

    async def get_user_channel(self, guild: discord.Guild, user) -> Optional[discord.abc.Connectable]:
        """Find the voice channel of a user.
        Layer 1: discord.py cache (needs intents.voice_states)
        Layer 2: scan every voice channel's member list
        Layer 3: ask Discord directly over REST (works even if the cache is empty)
        """
        self.last_vc_error = ""

        # 1) cache
        voice = getattr(user, "voice", None)
        if voice is not None and voice.channel is not None:
            return voice.channel
        member = guild.get_member(user.id)
        if member is not None and member.voice is not None and member.voice.channel is not None:
            return member.voice.channel
        for ch in list(guild.voice_channels) + list(guild.stage_channels):
            if any(m.id == user.id for m in ch.members):
                return ch

        # 2) REST
        try:
            data = await self.bot.http.request(discord.http.Route(
                "GET", "/guilds/{guild_id}/voice-states/{user_id}",
                guild_id=guild.id, user_id=user.id))
            cid = data.get("channel_id") if isinstance(data, dict) else None
            if cid:
                ch = guild.get_channel(int(cid))
                if ch is None:
                    try:
                        ch = await self.bot.fetch_channel(int(cid))
                    except Exception:
                        ch = None
                if ch is not None:
                    return ch
                self.last_vc_error = "Found the voice state but could not load the channel (missing View Channel permission?)."
            else:
                self.last_vc_error = "User is not in a voice channel."
        except discord.NotFound:
            self.last_vc_error = "User is not in a voice channel."
        except discord.Forbidden as e:
            self.last_vc_error = f"Discord refused the voice-state lookup (403): {e}"
            print(f"[music] REST voice-state forbidden: {e}")
        except Exception as e:
            self.last_vc_error = f"Voice-state lookup failed: {type(e).__name__}: {e}"
            print(f"[music] REST voice-state failed: {type(e).__name__}: {e}")
            traceback.print_exc()
        return None

    def no_vc_embed(self) -> discord.Embed:
        """Error message for 'user not in VC' that also explains intent problems."""
        embed = make_embed("Join a voice channel first.")
        embed.set_footer(
            text=f"music.py v3 | voice_states={self.bot.intents.voice_states} "
                 f"members={self.bot.intents.members} | {self.last_vc_error or 'no error'}")
        return embed

    async def ensure_voice(self, ctx: commands.Context) -> bool:
        channel = await self.get_user_channel(ctx.guild, ctx.author)
        if channel is None:
            await ctx.send(embed=self.no_vc_embed())
            return False

        vc = ctx.guild.voice_client
        # a leftover non-wavelink / dead client must be cleaned first
        if vc is not None and not isinstance(vc, wavelink.Player):
            try:
                await vc.disconnect(force=True)
            except Exception:
                pass
            vc = None

        if vc is None:
            perms = channel.permissions_for(ctx.guild.me)
            if not (perms.connect and perms.speak):
                await ctx.send(embed=make_embed("I don't have permission to join/speak in this voice channel."))
                return False
            try:
                vc = await channel.connect(cls=wavelink.Player, self_deaf=True)
            except Exception as e:
                await ctx.send(embed=make_embed(f"Could not join the voice channel: `{e}`"))
                return False
            if not await wait_connected(vc):
                try:
                    await vc.disconnect()
                except Exception:
                    pass
                await ctx.send(embed=make_embed(
                    "Joined the voice channel but Lavalink could not connect to it. "
                    "Check that Lavalink is running and up to date, then try again."))
                return False
        elif vc.channel.id != channel.id:
            if vc.playing or vc.paused:
                await ctx.send(embed=make_embed(f"I'm already playing music in {vc.channel.mention}."))
                return False
            await vc.move_to(channel)
        return True

    def get_player(self, ctx: commands.Context, create: bool = False) -> Optional[GuildPlayer]:
        player = self.players.get(ctx.guild.id)
        if player is None and create:
            player = GuildPlayer(self, ctx.guild, ctx.channel)
            self.players[ctx.guild.id] = player
        if player:
            player.channel = ctx.channel
        return player

    async def active_player(self, ctx: commands.Context) -> Optional[GuildPlayer]:
        """Player must exist and the user must be in the same VC."""
        player = self.get_player(ctx)
        vc = ctx.guild.voice_client
        if player is None or vc is None:
            await ctx.send(embed=make_embed("Nothing is playing right now."))
            return None
        user_channel = await self.get_user_channel(ctx.guild, ctx.author)
        if user_channel is None or user_channel.id != vc.channel.id:
            await ctx.send(embed=make_embed("Stay in the same voice channel as me."))
            return None
        return player

    # ----------------------------------------------------------- commands
    @commands.hybrid_command(name="join", description="Bring the bot to your voice channel")
    async def join(self, ctx: commands.Context):
        if await self.ensure_voice(ctx):
            await ctx.send(embed=make_embed(f"Joined {ctx.guild.voice_client.channel.mention}"))

    @commands.hybrid_command(name="leave", aliases=["disconnect", "dc"], description="Make the bot leave the voice channel")
    async def leave(self, ctx: commands.Context):
        if ctx.guild.voice_client is None:
            return await ctx.send(embed=make_embed("I'm not in any voice channel."))
        # leaving on purpose also turns 24/7 mode off, otherwise the bot would rejoin
        was_247 = self.stay.pop(str(ctx.guild.id), None) is not None
        if was_247:
            save_stay(self.stay)
        await self.destroy(ctx.guild)
        text = "Left the voice channel."
        if was_247:
            text += "\n24/7 mode was turned off."
        await ctx.send(embed=make_embed(text))

    @commands.hybrid_command(name="247", aliases=["24/7", "stay"], description="Keep the bot in the voice channel 24/7 (on/off)")
    @commands.has_guild_permissions(manage_guild=True)
    async def twentyfourseven(self, ctx: commands.Context):
        await ctx.defer()
        key = str(ctx.guild.id)

        # already on -> turn it off
        if key in self.stay:
            self.stay.pop(key, None)
            save_stay(self.stay)
            player = self.players.get(ctx.guild.id)
            if player:
                player.wakeup.set()  # idle timer starts again
                return await ctx.send(embed=make_embed(
                    "24/7 mode is now **off**. I will leave the voice channel after being idle."))
            if ctx.guild.voice_client is not None:
                await self.destroy(ctx.guild)
                return await ctx.send(embed=make_embed(
                    "24/7 mode is now **off** and I left the voice channel."))
            return await ctx.send(embed=make_embed("24/7 mode is now **off**."))

        # turn it on (the bot joins the voice channel of the person who used the command)
        if not await self.ensure_voice(ctx):
            return  # ensure_voice already told the user why

        vc = ctx.guild.voice_client
        self.stay[key] = vc.channel.id
        save_stay(self.stay)
        player = self.players.get(ctx.guild.id)
        if player:
            player.wakeup.set()  # stop the idle timer
        await ctx.send(embed=make_embed(
            f"24/7 mode is now **on**. I will stay in {vc.channel.mention} and rejoin if I get disconnected."))

    @commands.hybrid_command(name="play", aliases=["p"], description="Play a song (name or link)")
    @app_commands.describe(query="Song name or link")
    async def play(self, ctx: commands.Context, *, query: str):
        await ctx.defer()

        # check the VC first so we never search/join for nothing
        if not await self.ensure_voice(ctx):
            return  # ensure_voice already told the user why

        try:
            playables, playlist_name = await self.extract(query)
        except Exception as e:
            return await ctx.send(embed=make_embed(f"Could not find the song: `{str(e)[:200]}`"))

        tracks = [make_track(p, query, ctx.author) for p in playables]
        if playlist_name is not None:
            for t in tracks:
                t.from_playlist = True
        player = self.get_player(ctx, create=True)
        start_pos = len(player.queue) + 1

        if playlist_name is None:
            player.add(tracks[0])
            await ctx.send(embed=enqueued_embed(tracks[0], start_pos))
        else:
            player.add_many(tracks)
            await ctx.send(embed=playlist_embed(playlist_name, len(tracks), tracks[0]))

    @commands.hybrid_command(name="pause", description="Pause the song")
    async def pause(self, ctx: commands.Context):
        if not await self.active_player(ctx):
            return
        vc: wavelink.Player = ctx.guild.voice_client
        if vc.playing and not vc.paused:
            await vc.pause(True)
            await ctx.send(embed=make_embed("Paused."))
        else:
            await ctx.send(embed=make_embed("Nothing is playing."))

    @commands.hybrid_command(name="resume", description="Resume the song")
    async def resume(self, ctx: commands.Context):
        if not await self.active_player(ctx):
            return
        vc: wavelink.Player = ctx.guild.voice_client
        if vc.paused:
            await vc.pause(False)
            await ctx.send(embed=make_embed("Resumed."))
        else:
            await ctx.send(embed=make_embed("The song is not paused."))

    @commands.hybrid_command(name="skip", aliases=["s"], description="Skip the current song")
    async def skip(self, ctx: commands.Context):
        player = await self.active_player(ctx)
        if not player:
            return
        vc: wavelink.Player = ctx.guild.voice_client
        if not vc.playing:
            return await ctx.send(embed=make_embed("Nothing to skip."))
        player.skipped = True
        await vc.skip(force=True)
        await ctx.send(embed=make_embed("Skipped."))

    @commands.hybrid_command(name="stop", description="Stop the music and clear the queue")
    async def stop(self, ctx: commands.Context):
        player = await self.active_player(ctx)
        if not player:
            return
        player.queue.clear()
        player.loop_mode = "off"
        player.skipped = True
        vc: wavelink.Player = ctx.guild.voice_client
        if vc.playing:
            await vc.skip(force=True)
        await ctx.send(embed=make_embed("Stopped and queue cleared."))

    @commands.hybrid_command(name="queue", aliases=["q"], description="Show the queue")
    async def queue(self, ctx: commands.Context):
        embed = self.queue_embed(self.get_player(ctx))
        if embed is None:
            return await ctx.send(embed=make_embed("The queue is empty."))
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="nowplaying", aliases=["np"], description="Show what is playing now")
    async def nowplaying(self, ctx: commands.Context):
        player = self.get_player(ctx)
        if player is None or player.current is None:
            return await ctx.send(embed=make_embed("Nothing is playing right now."))
        await ctx.send(embed=now_playing_embed(player.current),
                       view=NowPlayingView(player, player.current))

    @commands.hybrid_command(name="volume", aliases=["vol"], description="Set the volume (1-100)")
    @app_commands.describe(level="1 to 100")
    async def volume(self, ctx: commands.Context, level: commands.Range[int, 1, 100]):
        player = await self.active_player(ctx)
        if not player:
            return
        player.volume = level / 100
        vc: wavelink.Player = ctx.guild.voice_client
        await vc.set_volume(level)
        await ctx.send(embed=make_embed(f"Volume set: **{level}%**"))

    @commands.hybrid_command(name="loop", description="Loop mode: off / track / queue")
    @app_commands.describe(mode="off, track or queue")
    async def loop(self, ctx: commands.Context, mode: Literal["off", "track", "queue"]):
        player = await self.active_player(ctx)
        if not player:
            return
        player.loop_mode = mode
        await ctx.send(embed=make_embed(f"Loop mode: **{mode}**"))

    @commands.hybrid_command(name="shuffle", description="Shuffle the queue")
    async def shuffle(self, ctx: commands.Context):
        player = await self.active_player(ctx)
        if not player:
            return
        if len(player.queue) < 2:
            return await ctx.send(embed=make_embed("Not enough songs to shuffle."))
        random.shuffle(player.queue)
        await ctx.send(embed=make_embed("Queue shuffled."))

    @commands.hybrid_command(name="remove", description="Remove a song from the queue")
    @app_commands.describe(position="Position number in the queue")
    async def remove(self, ctx: commands.Context, position: commands.Range[int, 1, 1000]):
        player = await self.active_player(ctx)
        if not player:
            return
        if position > len(player.queue):
            return await ctx.send(embed=make_embed("There is no song at this position."))
        track = player.queue.pop(position - 1)
        await ctx.send(embed=make_embed(f"Removed: **{clean_title(track.title)}**"))

    @commands.hybrid_command(name="clearqueue", aliases=["cq"], description="Clear the queue (the current song keeps playing)")
    async def clearqueue(self, ctx: commands.Context):
        player = await self.active_player(ctx)
        if not player:
            return
        player.queue.clear()
        await ctx.send(embed=make_embed("Queue cleared."))

    @commands.hybrid_command(name="testtone", description="Test the Lavalink server connection")
    async def testtone(self, ctx: commands.Context):
        if not wavelink.Pool.nodes:
            return await ctx.send(embed=make_embed(
                f"Not connected to Lavalink.\nURI: `{LAVALINK_URI}`\n"
                f"Check that the server is running and the password is correct."))
        node = next(iter(wavelink.Pool.nodes.values()))
        await ctx.send(embed=make_embed(
            f"Lavalink connected.\n"
            f"• Node: `{node.identifier}`\n"
            f"• Status: `{node.status.name}`\n"
            f"• Active players: `{len(node.players)}`"))

    @commands.hybrid_command(name="vcdebug", description="Debug voice channel detection")
    async def vcdebug(self, ctx: commands.Context):
        ch = await self.get_user_channel(ctx.guild, ctx.author)
        await ctx.send(embed=make_embed(
            f"• voice_states intent: `{self.bot.intents.voice_states}`\n"
            f"• members intent: `{self.bot.intents.members}`\n"
            f"• author.voice: `{getattr(ctx.author, 'voice', None)}`\n"
            f"• detected channel: `{ch}`\n"
            f"• last error: `{self.last_vc_error or 'none'}`"))

    # ----------------------------------------------------------- listeners
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState,
                                    after: discord.VoiceState):
        guild = member.guild

        # bot got disconnected / kicked / moved
        if self.bot.user and member.id == self.bot.user.id:
            if after.channel is None and before.channel is not None:
                self._status_wanted.pop(before.channel.id, None)
                self._status_last.pop(before.channel.id, None)
                await self.set_vc_status(before.channel, "")
                player = self.players.pop(guild.id, None)
                if player:
                    await player.delete_np()
                    if player.task is not asyncio.current_task():
                        player.task.cancel()
                # 24/7 mode: come back to the saved voice channel
                if self.is_247(guild.id) and not self._closing:
                    self._spawn(self.rejoin_247(guild.id))
            elif (after.channel is not None and before.channel is not None
                  and after.channel.id != before.channel.id):
                # moved to another voice channel -> show the song there too
                player = self.players.get(guild.id)
                if player and player.current:
                    self.update_status(after.channel, status_text(player.current))
                if self.is_247(guild.id):
                    # stay in the new channel from now on
                    self.stay[str(guild.id)] = after.channel.id
                    save_stay(self.stay)
            return

        # everyone left the VC -> leave after 60s if still alone (not in 24/7 mode)
        vc = guild.voice_client
        if vc and vc.channel and before.channel == vc.channel and not member.bot:
            if self.is_247(guild.id):
                return
            if all(m.bot for m in vc.channel.members):
                await asyncio.sleep(60)
                vc = guild.voice_client
                if (vc and vc.channel and not self.is_247(guild.id)
                        and all(m.bot for m in vc.channel.members)):
                    await self.destroy(guild)


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))