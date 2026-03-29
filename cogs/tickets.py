"""
WakeSettings — Ticket System Cog
─────────────────────────────────
Features:
  • 5 ticket categories via Select Menu dropdown
  • Per-category Modal with custom questions
  • Private channel per ticket  (ticket-0001-username)
  • One open ticket per user per category
  • Control panel inside ticket: Close / Claim / Transcript / Add Member
  • Claim system — renames channel, pings staff
  • Transcript (.txt) generated on close
  • Auto-close after configurable inactivity hours
  • Full logging to log channel
  • Persistent Views (survive restarts)
  • Ticket counter stored in data/tickets.json
"""

import discord
from discord.ext import commands, tasks
from discord import app_commands
import os, json, asyncio
from datetime import datetime, timezone, timedelta
from utils.transcript import generate_transcript

# ─────────────────────────────────────────────
#  Config from .env
# ─────────────────────────────────────────────
GUILD_ID              = int(os.getenv("GUILD_ID", "0"))
TICKET_CATEGORY_ID    = int(os.getenv("TICKET_CATEGORY_ID", "0"))   # Discord category for ticket channels
SUPPORT_ROLE_ID       = int(os.getenv("SUPPORT_ROLE_ID", "0"))      # Role that can see all tickets
LOG_CHANNEL_ID        = int(os.getenv("LOG_CHANNEL_ID", "0"))
TRANSCRIPT_CHANNEL_ID = int(os.getenv("TRANSCRIPT_CHANNEL_ID", "0")) # Where transcripts are posted
AUTO_CLOSE_HOURS      = int(os.getenv("AUTO_CLOSE_HOURS", "24"))    # 0 = disabled

DATA_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "tickets.json")

# ─────────────────────────────────────────────
#  Ticket Categories Definition
# ─────────────────────────────────────────────
CATEGORIES = {
    "support": {
        "label":       "🔧 Support",
        "description": "Allgemeiner Support & Hilfe",
        "emoji":       "🔧",
        "color":       0x7B2FBE,
        "questions": [
            ("Beschreibe dein Problem", "Was ist dein Problem? Sei so genau wie möglich.", True),
            ("Was hast du bereits versucht?", "Hast du schon etwas versucht um das Problem zu lösen?", False),
        ],
    },
    "kaufen": {
        "label":       "🛒 Script Kaufen",
        "description": "FiveM Script kaufen oder anfragen",
        "emoji":       "🛒",
        "color":       0x9B59B6,
        "questions": [
            ("Welches Script interessiert dich?", "z.B. HUD, Inventory, Garage, Custom...", True),
            ("Dein Budget (€)?", "Wie viel bist du bereit auszugeben?", True),
            ("Discord-Tag / Kontakt", "Dein Discord oder weitere Kontaktinfos", False),
        ],
    },
    "commission": {
        "label":       "🎨 Commission",
        "description": "Custom-Entwicklung & individuelle Scripts",
        "emoji":       "🎨",
        "color":       0xA855F7,
        "questions": [
            ("Was soll entwickelt werden?", "Beschreibe deine Idee so detailliert wie möglich.", True),
            ("Referenzen / Inspirationen", "Hast du Beispiele oder Referenzen? (optional)", False),
            ("Budget & Deadline (€/Datum)", "z.B. 150€ — bis 15. April 2026", True),
        ],
    },
    "report": {
        "label":       "🚨 Report",
        "description": "Einen User oder Betrug melden",
        "emoji":       "🚨",
        "color":       0xE74C3C,
        "questions": [
            ("Wen möchtest du reporten?", "User-Tag oder ID des gemeldeten Users", True),
            ("Was ist passiert?", "Beschreibe den Vorfall detailliert.", True),
            ("Beweise (Screenshots/Links)", "Füge hier Links zu Beweisen ein (optional)", False),
        ],
    },
    "bewerbung": {
        "label":       "📋 Staff Bewerbung",
        "description": "Bewirb dich als Teammitglied",
        "emoji":       "📋",
        "color":       0x3498DB,
        "questions": [
            ("Wie heißt du & wie alt bist du?", "Dein Name und dein Alter", True),
            ("Warum möchtest du Staff werden?", "Erkläre deine Motivation", True),
            ("Erfahrungen im Discord-/FiveM-Bereich?", "Bisherige Erfahrungen als Mod/Admin/Dev etc.", False),
        ],
    },
}

# ─────────────────────────────────────────────
#  Data Persistence
# ─────────────────────────────────────────────
def load_data() -> dict:
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    if not os.path.exists(DATA_FILE):
        return {"counter": 0, "active": {}}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"counter": 0, "active": {}}

def save_data(data: dict):
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def next_ticket_number() -> str:
    data = load_data()
    data["counter"] = data.get("counter", 0) + 1
    save_data(data)
    return f"{data['counter']:04d}"

def register_ticket(channel_id: int, user_id: int, category: str, ticket_num: str):
    data = load_data()
    data["active"][str(channel_id)] = {
        "ticket_num":   ticket_num,
        "user_id":      user_id,
        "category":     category,
        "created_at":   datetime.now(timezone.utc).isoformat(),
        "last_message": datetime.now(timezone.utc).isoformat(),
        "claimed_by":   None,
        "closed":       False,
    }
    save_data(data)

def unregister_ticket(channel_id: int):
    data = load_data()
    data["active"].pop(str(channel_id), None)
    save_data(data)

def update_last_message(channel_id: int):
    data = load_data()
    key = str(channel_id)
    if key in data["active"]:
        data["active"][key]["last_message"] = datetime.now(timezone.utc).isoformat()
        save_data(data)

def get_ticket_info(channel_id: int) -> dict | None:
    data = load_data()
    return data["active"].get(str(channel_id))

def user_has_open_ticket(user_id: int, category: str) -> bool:
    data = load_data()
    for info in data["active"].values():
        if info["user_id"] == user_id and info["category"] == category and not info.get("closed"):
            return True
    return False

def set_claimed_by(channel_id: int, claimer_id: int | None):
    data = load_data()
    key = str(channel_id)
    if key in data["active"]:
        data["active"][key]["claimed_by"] = claimer_id
        save_data(data)


# ─────────────────────────────────────────────
#  Helper: Log to log channel
# ─────────────────────────────────────────────
async def send_log(bot: commands.Bot, embed: discord.Embed):
    if not LOG_CHANNEL_ID:
        return
    guild = bot.get_guild(GUILD_ID)
    if not guild:
        return
    ch = guild.get_channel(LOG_CHANNEL_ID)
    if ch:
        try:
            await ch.send(embed=embed)
        except Exception:
            pass


# ─────────────────────────────────────────────
#  Modals — per category, dynamic questions
# ─────────────────────────────────────────────
class TicketModal(discord.ui.Modal):
    def __init__(self, category_key: str, bot: commands.Bot):
        cat = CATEGORIES[category_key]
        super().__init__(title=f"Ticket: {cat['label']}")
        self.category_key = category_key
        self.bot = bot

        self.inputs = []
        for (label, placeholder, required) in cat["questions"]:
            item = discord.ui.TextInput(
                label=label,
                placeholder=placeholder,
                required=required,
                style=discord.TextStyle.paragraph if len(label) > 40 else discord.TextStyle.short,
                max_length=500,
            )
            self.add_item(item)
            self.inputs.append(item)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)

        guild    = interaction.guild
        member   = interaction.user
        cat      = CATEGORIES[self.category_key]
        cat_key  = self.category_key

        # One ticket per user per category check
        if user_has_open_ticket(member.id, cat_key):
            await interaction.followup.send(
                f"⚠️ Du hast bereits ein offenes **{cat['label']}**-Ticket! Schließe es zuerst.",
                ephemeral=True
            )
            return

        ticket_num  = next_ticket_number()
        channel_name = f"ticket-{ticket_num}-{member.name[:16].lower().replace(' ', '-')}"

        # Permissions
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member:             discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            guild.me:           discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                manage_messages=True,
                read_message_history=True,
                attach_files=True,
            ),
        }

        support_role = guild.get_role(SUPPORT_ROLE_ID)
        if support_role:
            overwrites[support_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                manage_messages=True,
            )

        ticket_category = guild.get_channel(TICKET_CATEGORY_ID) if TICKET_CATEGORY_ID else None

        try:
            channel = await guild.create_text_channel(
                name=channel_name,
                overwrites=overwrites,
                category=ticket_category,
                topic=f"Ticket #{ticket_num} | {cat['label']} | {member} ({member.id})",
                reason=f"Ticket #{ticket_num} opened by {member}",
            )
        except discord.Forbidden:
            await interaction.followup.send("❌ Ich habe keine Berechtigung, Channels zu erstellen.", ephemeral=True)
            return

        register_ticket(channel.id, member.id, cat_key, ticket_num)

        # ── Opening Embed ────────────────────
        answers_text = ""
        for i, inp in enumerate(self.inputs):
            if inp.value.strip():
                q_label = CATEGORIES[cat_key]["questions"][i][0]
                answers_text += f"**{q_label}**\n{inp.value.strip()}\n\n"

        embed = discord.Embed(
            title=f"{cat['emoji']} Ticket #{ticket_num} — {cat['label']}",
            description=(
                f"Hallo {member.mention}, willkommen in deinem Ticket!\n\n"
                f"Unser Team wird sich so schnell wie möglich um dein Anliegen kümmern.\n\n"
                "─────────────────────────────────"
            ),
            color=cat["color"],
        )
        if answers_text:
            embed.add_field(name="📋 Deine Angaben", value=answers_text.strip(), inline=False)
        embed.add_field(
            name="ℹ️ Info",
            value=(
                f"👤 Geöffnet von: {member.mention}\n"
                f"📂 Kategorie: {cat['label']}\n"
                f"🕐 Erstellt: <t:{int(datetime.now(timezone.utc).timestamp())}:F>"
            ),
            inline=False,
        )
        embed.set_footer(text=f".gg/wakesettings  •  Ticket #{ticket_num}")
        embed.set_thumbnail(url=member.display_avatar.url)

        # ── Control Buttons ──────────────────
        view = TicketControlView(ticket_num=ticket_num, opener_id=member.id)

        ping_msg = f"{member.mention}"
        if support_role:
            ping_msg += f" | {support_role.mention}"

        await channel.send(content=ping_msg, embed=embed, view=view)

        # ── Notify user ──────────────────────
        confirm = discord.Embed(
            title="✅ Ticket erstellt",
            description=f"Dein Ticket wurde geöffnet: {channel.mention}",
            color=cat["color"],
        )
        await interaction.followup.send(embed=confirm, ephemeral=True)

        # ── Log ──────────────────────────────
        log = discord.Embed(title="🎫 Ticket Geöffnet", color=cat["color"])
        log.add_field(name="Ticket", value=f"`#{ticket_num}` — {channel.mention}", inline=False)
        log.add_field(name="User", value=f"{member} (`{member.id}`)", inline=True)
        log.add_field(name="Kategorie", value=cat["label"], inline=True)
        log.set_thumbnail(url=member.display_avatar.url)
        log.timestamp = discord.utils.utcnow()
        await send_log(self.bot, log)


# ─────────────────────────────────────────────
#  Close Modal — reason input
# ─────────────────────────────────────────────
class CloseModal(discord.ui.Modal, title="Ticket schließen"):
    reason = discord.ui.TextInput(
        label="Grund für das Schließen",
        placeholder="z.B. Problem gelöst, Keine Antwort, Spam...",
        required=False,
        max_length=300,
        style=discord.TextStyle.paragraph,
    )

    def __init__(self, bot: commands.Bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction):
        channel = interaction.channel
        closer  = interaction.user
        reason  = self.reason.value.strip() or "Kein Grund angegeben"

        info = get_ticket_info(channel.id)
        if not info:
            await interaction.response.send_message("❌ Kein aktives Ticket in diesem Channel.", ephemeral=True)
            return

        await interaction.response.defer()

        # Generate transcript
        transcript_file = await generate_transcript(channel)

        # Post transcript
        if TRANSCRIPT_CHANNEL_ID:
            tr_channel = interaction.guild.get_channel(TRANSCRIPT_CHANNEL_ID)
            if tr_channel:
                tr_embed = discord.Embed(
                    title=f"📋 Transcript — Ticket #{info['ticket_num']}",
                    description=(
                        f"**Kategorie:** {CATEGORIES[info['category']]['label']}\n"
                        f"**Geöffnet von:** <@{info['user_id']}>\n"
                        f"**Geschlossen von:** {closer.mention}\n"
                        f"**Grund:** {reason}"
                    ),
                    color=0x7B2FBE,
                )
                tr_embed.timestamp = discord.utils.utcnow()
                await tr_channel.send(embed=tr_embed, file=transcript_file)
                # regenerate since file was consumed
                transcript_file = await generate_transcript(channel)

        # DM transcript to ticket opener
        opener = interaction.guild.get_member(info["user_id"])
        if opener:
            try:
                dm_embed = discord.Embed(
                    title=f"🎫 Dein Ticket #{info['ticket_num']} wurde geschlossen",
                    description=(
                        f"**Grund:** {reason}\n\n"
                        "Im Anhang findest du das Transcript deines Tickets."
                    ),
                    color=0x7B2FBE,
                )
                dm_embed.set_footer(text=".gg/wakesettings")
                await opener.send(embed=dm_embed, file=transcript_file)
            except (discord.Forbidden, discord.HTTPException):
                pass  # DMs closed

        # Closing message
        close_embed = discord.Embed(
            title="🔒 Ticket wird geschlossen",
            description=f"**Geschlossen von:** {closer.mention}\n**Grund:** {reason}\n\nDieser Channel wird in 5 Sekunden gelöscht.",
            color=0xFF4444,
        )
        await channel.send(embed=close_embed)

        # Log
        cat = CATEGORIES[info["category"]]
        log = discord.Embed(title="🔒 Ticket Geschlossen", color=0xFF4444)
        log.add_field(name="Ticket", value=f"`#{info['ticket_num']}`", inline=True)
        log.add_field(name="Kategorie", value=cat["label"], inline=True)
        log.add_field(name="Geöffnet von", value=f"<@{info['user_id']}>", inline=True)
        log.add_field(name="Geschlossen von", value=f"{closer} (`{closer.id}`)", inline=True)
        log.add_field(name="Grund", value=reason, inline=False)
        log.timestamp = discord.utils.utcnow()
        await send_log(self.bot, log)

        unregister_ticket(channel.id)

        await asyncio.sleep(5)
        try:
            await channel.delete(reason=f"Ticket #{info['ticket_num']} closed by {closer}")
        except discord.Forbidden:
            pass


# ─────────────────────────────────────────────
#  Add Member Modal
# ─────────────────────────────────────────────
class AddMemberModal(discord.ui.Modal, title="Member hinzufügen"):
    user_input = discord.ui.TextInput(
        label="User ID oder @Mention",
        placeholder="z.B. 123456789012345678",
        required=True,
        max_length=100,
    )

    def __init__(self, bot: commands.Bot):
        super().__init__()
        self.bot = bot

    async def on_submit(self, interaction: discord.Interaction):
        raw   = self.user_input.value.strip().lstrip("<@!").rstrip(">")
        guild = interaction.guild
        member = None
        try:
            member = guild.get_member(int(raw)) or await guild.fetch_member(int(raw))
        except Exception:
            await interaction.response.send_message("❌ User nicht gefunden. Bitte eine gültige User-ID eingeben.", ephemeral=True)
            return

        await interaction.channel.set_permissions(
            member,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )
        embed = discord.Embed(
            description=f"✅ {member.mention} wurde zum Ticket hinzugefügt von {interaction.user.mention}.",
            color=0x7B2FBE,
        )
        await interaction.response.send_message(embed=embed)


# ─────────────────────────────────────────────
#  Ticket Control View (inside ticket channel)
# ─────────────────────────────────────────────
class TicketControlView(discord.ui.View):
    def __init__(self, ticket_num: str = "0000", opener_id: int = 0):
        super().__init__(timeout=None)
        self.ticket_num = ticket_num
        self.opener_id  = opener_id

    def _is_staff_or_opener(self, interaction: discord.Interaction) -> bool:
        member = interaction.user
        if member.guild_permissions.administrator:
            return True
        support_role = interaction.guild.get_role(SUPPORT_ROLE_ID)
        if support_role and support_role in member.roles:
            return True
        info = get_ticket_info(interaction.channel.id)
        if info and info["user_id"] == member.id:
            return True
        return False

    # ── 🔒 Close ────────────────────────────
    @discord.ui.button(
        label="Schließen",
        emoji="🔒",
        style=discord.ButtonStyle.red,
        custom_id="ticket_close",
        row=0,
    )
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_staff_or_opener(interaction):
            await interaction.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return
        await interaction.response.send_modal(CloseModal(bot=interaction.client))

    # ── 👤 Claim ─────────────────────────────
    @discord.ui.button(
        label="Claimen",
        emoji="👤",
        style=discord.ButtonStyle.blurple,
        custom_id="ticket_claim",
        row=0,
    )
    async def claim_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = interaction.user
        support_role = interaction.guild.get_role(SUPPORT_ROLE_ID)
        is_staff = (
            member.guild_permissions.administrator
            or (support_role and support_role in member.roles)
        )
        if not is_staff:
            await interaction.response.send_message("❌ Nur Staff kann Tickets claimen.", ephemeral=True)
            return

        info = get_ticket_info(interaction.channel.id)
        if not info:
            await interaction.response.send_message("❌ Ticket-Daten nicht gefunden.", ephemeral=True)
            return

        if info.get("claimed_by"):
            claimer = interaction.guild.get_member(info["claimed_by"])
            await interaction.response.send_message(
                f"⚠️ Dieses Ticket ist bereits von {claimer.mention if claimer else 'jemandem'} geclaimed.",
                ephemeral=True,
            )
            return

        set_claimed_by(interaction.channel.id, member.id)

        # Rename channel
        new_name = f"claimed-{info['ticket_num']}-{member.name[:16].lower().replace(' ', '-')}"
        try:
            await interaction.channel.edit(name=new_name)
        except (discord.Forbidden, discord.HTTPException):
            pass

        embed = discord.Embed(
            description=f"👤 **{member.mention}** hat dieses Ticket geclaimed und kümmert sich darum.",
            color=0x7B2FBE,
        )
        embed.set_footer(text=f"Ticket #{info['ticket_num']}")
        await interaction.response.send_message(embed=embed)

        # Update button to show who claimed
        button.label = f"Geclaimed: {member.display_name}"
        button.style = discord.ButtonStyle.gray
        button.disabled = True
        await interaction.message.edit(view=self)

        log = discord.Embed(title="👤 Ticket Geclaimed", color=0x7B2FBE)
        log.add_field(name="Ticket", value=f"`#{info['ticket_num']}`", inline=True)
        log.add_field(name="Geclaimed von", value=f"{member} (`{member.id}`)", inline=True)
        log.timestamp = discord.utils.utcnow()
        await send_log(interaction.client, log)

    # ── 📋 Transcript ────────────────────────
    @discord.ui.button(
        label="Transcript",
        emoji="📋",
        style=discord.ButtonStyle.gray,
        custom_id="ticket_transcript",
        row=0,
    )
    async def transcript_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self._is_staff_or_opener(interaction):
            await interaction.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        file = await generate_transcript(interaction.channel)
        info = get_ticket_info(interaction.channel.id)
        num  = info["ticket_num"] if info else "????"

        embed = discord.Embed(
            title=f"📋 Transcript — Ticket #{num}",
            description="Hier ist das aktuelle Transcript dieses Tickets.",
            color=0x7B2FBE,
        )
        await interaction.followup.send(embed=embed, file=file, ephemeral=True)

    # ── ➕ Add Member ─────────────────────────
    @discord.ui.button(
        label="Member hinzufügen",
        emoji="➕",
        style=discord.ButtonStyle.gray,
        custom_id="ticket_add_member",
        row=1,
    )
    async def add_member_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_staff = (
            interaction.user.guild_permissions.administrator
            or (interaction.guild.get_role(SUPPORT_ROLE_ID) in interaction.user.roles if SUPPORT_ROLE_ID else False)
        )
        if not is_staff:
            await interaction.response.send_message("❌ Nur Staff kann Member hinzufügen.", ephemeral=True)
            return
        await interaction.response.send_modal(AddMemberModal(bot=interaction.client))


# ─────────────────────────────────────────────
#  Ticket Panel Select Menu
# ─────────────────────────────────────────────
class TicketSelectMenu(discord.ui.Select):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        options = [
            discord.SelectOption(
                label=cat["label"],
                value=key,
                description=cat["description"],
                emoji=cat["emoji"],
            )
            for key, cat in CATEGORIES.items()
        ]
        super().__init__(
            placeholder="📂 Wähle eine Ticket-Kategorie...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket_select_menu",
        )

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0]
        if selected not in CATEGORIES:
            await interaction.response.send_message("❌ Unbekannte Kategorie.", ephemeral=True)
            return
        modal = TicketModal(category_key=selected, bot=self.bot)
        await interaction.response.send_modal(modal)


class TicketPanelView(discord.ui.View):
    def __init__(self, bot: commands.Bot):
        super().__init__(timeout=None)
        self.add_item(TicketSelectMenu(bot=bot))


# ─────────────────────────────────────────────
#  Persistent View Reconstructor
#  (rebuilds views on bot restart without bot ref for selects)
# ─────────────────────────────────────────────
class PersistentTicketPanelView(discord.ui.View):
    """Lightweight persistent view for the panel — just needs custom_id."""
    def __init__(self):
        super().__init__(timeout=None)
        # The select menu needs to be re-registered with bot context
        # We handle this by re-sending the view when the cog loads

class PersistentControlView(discord.ui.View):
    """Persistent control view for ticket channels (survives restarts)."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Schließen", emoji="🔒", style=discord.ButtonStyle.red,
                       custom_id="ticket_close", row=0)
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(CloseModal(bot=interaction.client))

    @discord.ui.button(label="Claimen", emoji="👤", style=discord.ButtonStyle.blurple,
                       custom_id="ticket_claim", row=0)
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = interaction.user
        support_role = interaction.guild.get_role(SUPPORT_ROLE_ID)
        is_staff = (
            member.guild_permissions.administrator
            or (support_role and support_role in member.roles)
        )
        if not is_staff:
            await interaction.response.send_message("❌ Nur Staff kann Tickets claimen.", ephemeral=True)
            return
        info = get_ticket_info(interaction.channel.id)
        if not info:
            await interaction.response.send_message("❌ Ticket-Daten nicht gefunden.", ephemeral=True)
            return
        if info.get("claimed_by"):
            claimer = interaction.guild.get_member(info["claimed_by"])
            await interaction.response.send_message(
                f"⚠️ Bereits geclaimed von {claimer.mention if claimer else 'jemandem'}.",
                ephemeral=True,
            )
            return
        set_claimed_by(interaction.channel.id, member.id)
        try:
            new_name = f"claimed-{info['ticket_num']}-{member.name[:16].lower().replace(' ', '-')}"
            await interaction.channel.edit(name=new_name)
        except Exception:
            pass
        embed = discord.Embed(
            description=f"👤 **{member.mention}** hat dieses Ticket geclaimed.",
            color=0x7B2FBE,
        )
        await interaction.response.send_message(embed=embed)
        log = discord.Embed(title="👤 Ticket Geclaimed", color=0x7B2FBE)
        log.add_field(name="Ticket", value=f"`#{info['ticket_num']}`", inline=True)
        log.add_field(name="Von", value=f"{member}", inline=True)
        log.timestamp = discord.utils.utcnow()
        await send_log(interaction.client, log)

    @discord.ui.button(label="Transcript", emoji="📋", style=discord.ButtonStyle.gray,
                       custom_id="ticket_transcript", row=0)
    async def transcript_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        member = interaction.user
        support_role = interaction.guild.get_role(SUPPORT_ROLE_ID)
        info = get_ticket_info(interaction.channel.id)
        is_allowed = (
            member.guild_permissions.administrator
            or (support_role and support_role in member.roles)
            or (info and info["user_id"] == member.id)
        )
        if not is_allowed:
            await interaction.response.send_message("❌ Keine Berechtigung.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        file = await generate_transcript(interaction.channel)
        num  = info["ticket_num"] if info else "????"
        embed = discord.Embed(title=f"📋 Transcript — Ticket #{num}", color=0x7B2FBE)
        await interaction.followup.send(embed=embed, file=file, ephemeral=True)

    @discord.ui.button(label="Member hinzufügen", emoji="➕", style=discord.ButtonStyle.gray,
                       custom_id="ticket_add_member", row=1)
    async def add_member_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        support_role = interaction.guild.get_role(SUPPORT_ROLE_ID)
        is_staff = (
            interaction.user.guild_permissions.administrator
            or (support_role and support_role in interaction.user.roles)
        )
        if not is_staff:
            await interaction.response.send_message("❌ Nur Staff kann Member hinzufügen.", ephemeral=True)
            return
        await interaction.response.send_modal(AddMemberModal(bot=interaction.client))


# ─────────────────────────────────────────────
#  Cog
# ─────────────────────────────────────────────
class TicketsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        if AUTO_CLOSE_HOURS > 0:
            self.auto_close_loop.start()

    def cog_unload(self):
        if AUTO_CLOSE_HOURS > 0:
            self.auto_close_loop.cancel()

    @commands.Cog.listener()
    async def on_ready(self):
        # Register persistent views
        self.bot.add_view(PersistentControlView())

    # ── Track last message for auto-close ───
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        if message.channel.id:
            update_last_message(message.channel.id)

    # ── Auto-Close Task ─────────────────────
    @tasks.loop(minutes=30)
    async def auto_close_loop(self):
        await self.bot.wait_until_ready()
        data   = load_data()
        cutoff = datetime.now(timezone.utc) - timedelta(hours=AUTO_CLOSE_HOURS)

        for ch_id_str, info in list(data["active"].items()):
            if info.get("closed"):
                continue
            try:
                last = datetime.fromisoformat(info.get("last_message", info["created_at"]))
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
            except Exception:
                continue

            if last < cutoff:
                guild   = self.bot.get_guild(GUILD_ID)
                channel = guild.get_channel(int(ch_id_str)) if guild else None
                if channel:
                    try:
                        embed = discord.Embed(
                            title="⏳ Auto-Close — Inaktivität",
                            description=(
                                f"Dieses Ticket wird automatisch geschlossen, da seit "
                                f"**{AUTO_CLOSE_HOURS} Stunden** keine Nachrichten mehr eingegangen sind.\n\n"
                                "Wird in 10 Sekunden gelöscht..."
                            ),
                            color=0xFF4444,
                        )
                        await channel.send(embed=embed)

                        # Log
                        log = discord.Embed(title="⏳ Auto-Close (Inaktivität)", color=0xFF9900)
                        log.add_field(name="Ticket", value=f"`#{info['ticket_num']}`", inline=True)
                        log.add_field(name="Inaktiv seit", value=f"{AUTO_CLOSE_HOURS}h", inline=True)
                        log.timestamp = discord.utils.utcnow()
                        await send_log(self.bot, log)

                        # Transcript
                        if TRANSCRIPT_CHANNEL_ID:
                            tr_ch = guild.get_channel(TRANSCRIPT_CHANNEL_ID)
                            if tr_ch:
                                file = await generate_transcript(channel)
                                tr_embed = discord.Embed(
                                    title=f"📋 Auto-Transcript — Ticket #{info['ticket_num']}",
                                    description=f"Geschlossen wegen Inaktivität.",
                                    color=0xFF9900,
                                )
                                await tr_ch.send(embed=tr_embed, file=file)

                        unregister_ticket(int(ch_id_str))
                        await asyncio.sleep(10)
                        await channel.delete(reason="Auto-closed: inactivity")
                    except Exception as e:
                        print(f"[WAKE] Auto-close error for {ch_id_str}: {e}")

    # ─────────────────────────────────────────
    #  Slash Commands
    # ─────────────────────────────────────────

    @app_commands.command(name="sendtickets", description="Sendet das Ticket-Panel in diesen Channel.")
    @app_commands.checks.has_permissions(administrator=True)
    async def sendtickets(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="🎫 WakeSettings — Support",
            description=(
                "## Brauchst du Hilfe oder möchtest etwas kaufen?\n\n"
                "Wähle unten die passende **Ticket-Kategorie** aus und "
                "unser Team wird sich so schnell wie möglich bei dir melden.\n\n"
                "─────────────────────────────────\n"
                "🔧 **Support** — Allgemeine Hilfe & Fragen\n"
                "🛒 **Script Kaufen** — FiveM Scripts anfragen\n"
                "🎨 **Commission** — Custom-Entwicklung\n"
                "🚨 **Report** — User oder Betrug melden\n"
                "📋 **Staff Bewerbung** — Werde Teil des Teams\n"
                "─────────────────────────────────\n\n"
                "> ⚠️ **Hinweis:** Bitte öffne nur ein Ticket pro Anliegen.\n"
                "> Spam oder Missbrauch führt zu einem Ban."
            ),
            color=0x7B2FBE,
        )
        banner_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "banner.png")
        file = None
        if os.path.exists(banner_path):
            file = discord.File(banner_path, filename="banner.png")
            embed.set_image(url="attachment://banner.png")
        embed.set_footer(
            text=".gg/wakesettings  •  Wähle eine Kategorie um ein Ticket zu öffnen",
            icon_url=interaction.guild.icon.url if interaction.guild.icon else None,
        )

        view = TicketPanelView(bot=self.bot)
        if file:
            await interaction.channel.send(file=file, embed=embed, view=view)
        else:
            await interaction.channel.send(embed=embed, view=view)

        await interaction.response.send_message("✅ Ticket-Panel gesendet!", ephemeral=True)

    @app_commands.command(name="closeticket", description="Schließt das aktuelle Ticket (Staff).")
    @app_commands.checks.has_permissions(manage_channels=True)
    async def closeticket(self, interaction: discord.Interaction):
        if not get_ticket_info(interaction.channel.id):
            await interaction.response.send_message("❌ Dies ist kein Ticket-Channel.", ephemeral=True)
            return
        await interaction.response.send_modal(CloseModal(bot=self.bot))

    @app_commands.command(name="addmember", description="Fügt einen Member zum Ticket hinzu (Staff).")
    @app_commands.checks.has_permissions(manage_channels=True)
    @app_commands.describe(member="Der Member, der hinzugefügt werden soll")
    async def addmember(self, interaction: discord.Interaction, member: discord.Member):
        if not get_ticket_info(interaction.channel.id):
            await interaction.response.send_message("❌ Dies ist kein Ticket-Channel.", ephemeral=True)
            return
        await interaction.channel.set_permissions(
            member,
            view_channel=True,
            send_messages=True,
            read_message_history=True,
        )
        embed = discord.Embed(
            description=f"✅ {member.mention} wurde von {interaction.user.mention} hinzugefügt.",
            color=0x7B2FBE,
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="ticketstats", description="Zeigt Ticket-Statistiken.")
    @app_commands.checks.has_permissions(administrator=True)
    async def ticketstats(self, interaction: discord.Interaction):
        data = load_data()
        active = [v for v in data["active"].values() if not v.get("closed")]
        cats_count = {}
        for v in active:
            cats_count[v["category"]] = cats_count.get(v["category"], 0) + 1

        embed = discord.Embed(title="📊 Ticket Statistiken", color=0x7B2FBE)
        embed.add_field(name="Gesamt erstellt", value=f"`{data['counter']}`", inline=True)
        embed.add_field(name="Aktuell offen", value=f"`{len(active)}`", inline=True)
        embed.add_field(name="\u200b", value="\u200b", inline=True)
        for key, cat in CATEGORIES.items():
            count = cats_count.get(key, 0)
            embed.add_field(name=cat["label"], value=f"`{count}` offen", inline=True)
        embed.timestamp = discord.utils.utcnow()
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(TicketsCog(bot))
