import discord
import pytest

import guilds
from scripts import role_rules
from guilds import perms

REFUSED = discord.Permissions(discord.Permissions.all().value & ~role_rules.SAFE.value)
RISKY = sorted({name for name, on in REFUSED if on})


def party(**kwargs):
    return guilds.make_guild(**kwargs).get_role(guilds.PARTY)


def test_plain_role_is_safe():
    role = party()
    assert role_rules.danger(role) is None
    assert role_rules.cannot_manage(role) is None
    assert role_rules.extra_access(role) == []


@pytest.mark.parametrize("permission", RISKY)
def test_every_risky_permission_is_refused(permission):
    assert role_rules.danger(party(party=perms(**{permission: True})))


@pytest.mark.parametrize("permission", RISKY)
def test_every_risky_permission_is_refused_in_a_channel(permission):
    role = party(overwrites=[(guilds.PARTY, {permission: True})])
    assert "in <#" in role_rules.danger(role)


@pytest.mark.parametrize(
    "permission",
    [
        "administrator",
        "manage_guild",
        "manage_roles",
        "ban_members",
        "kick_members",
        "manage_channels",
        "manage_messages",
        "manage_webhooks",
        "manage_threads",
        "manage_expressions",
        "moderate_members",
        "mention_everyone",
    ],
)
def test_the_list_itself_has_the_critical_permissions(permission):
    # Spelled out, so that growing SAFE can't shrink the test above along with it.
    assert not getattr(role_rules.SAFE, permission)


@pytest.mark.parametrize("permission", ["add_reactions", "attach_files", "change_nickname"])
def test_harmless_permissions_are_allowed(permission):
    assert role_rules.danger(party(party=perms(**{permission: True}))) is None


def test_copy_of_everyone_is_safe():
    same = perms(view_channel=True, send_messages=True, mention_everyone=True)
    assert role_rules.danger(party(party=same, everyone=same)) is None


def test_channel_allow_that_everyone_has_is_safe():
    role = party(
        everyone=perms(view_channel=True, send_messages=True, mention_everyone=True),
        overwrites=[(guilds.PARTY, {"mention_everyone": True})],
    )
    assert role_rules.danger(role) is None


def test_channel_allow_that_undoes_an_everyone_deny_is_refused():
    role = party(
        everyone=perms(view_channel=True, send_messages=True, mention_everyone=True),
        overwrites=[(guilds.PARTY, {"mention_everyone": True})],
        everyone_overwrite={"mention_everyone": True},
    )
    assert role_rules.danger(role)


def test_another_roles_overwrite_is_irrelevant():
    role = party(overwrites=[(guilds.ADMIN, {"manage_messages": True})])
    assert role_rules.danger(role) is None


@pytest.mark.parametrize(
    "role_id,reason",
    [(guilds.HIGH, "above my role"), (guilds.INTEGRATION, "integration"), (4004, "@everyone")],
)
def test_unmanageable_roles(role_id, reason):
    assert reason in role_rules.cannot_manage(guilds.make_guild().get_role(role_id))


def test_needs_manage_roles():
    role = party(bot_permissions=perms(embed_links=True))
    assert "Manage Roles" in role_rules.cannot_manage(role)


def test_role_level_with_the_bot_cannot_be_managed():
    guild = guilds.make_guild()
    assert role_rules.cannot_manage(guild.get_role(guilds.BOT_ROLE))


def test_warns_about_a_private_channel():
    role = party(
        overwrites=[(guilds.PARTY, {"view_channel": True})],
        everyone_overwrite={"view_channel": True},
    )
    assert role_rules.danger(role) is None
    assert role_rules.extra_access(role) == ["<#5005>"]


def test_warns_about_a_verification_gate():
    role = party(party=perms(view_channel=True), everyone=perms(send_messages=True))
    assert role_rules.extra_access(role)


def test_warns_about_a_read_only_channel():
    role = party(
        overwrites=[(guilds.PARTY, {"send_messages": True})],
        everyone_overwrite={"send_messages": True},
    )
    assert role_rules.extra_access(role) == ["<#5005>"]


def test_warns_about_a_posting_gate():
    role = party(party=perms(send_messages=True), everyone=perms(view_channel=True))
    assert role_rules.extra_access(role)


@pytest.mark.parametrize(
    "kind",
    [discord.ChannelType.voice, discord.ChannelType.stage_voice, discord.ChannelType.category],
)
def test_warns_about_a_locked_voice_channel(kind):
    role = party(
        everyone=perms(view_channel=True, send_messages=True, connect=True),
        overwrites=[(guilds.PARTY, {"connect": True})],
        everyone_overwrite={"connect": True},
        channel_type=kind,
    )
    assert role_rules.extra_access(role) == ["<#5005>"]


def test_warns_about_a_voice_gate():
    assert role_rules.extra_access(party(party=perms(connect=True)))


def test_connect_means_nothing_in_a_text_channel():
    # A channel synced to its category copies Connect along with everything else.
    role = party(
        everyone=perms(view_channel=True, send_messages=True, connect=True),
        overwrites=[(guilds.PARTY, {"connect": True})],
    )
    assert role_rules.extra_access(role) == []


def test_nothing_on_discords_two_factor_list_is_safe():
    assert not role_rules.SAFE.value & discord.Permissions.elevated().value


def test_a_permission_nobody_has_heard_of_is_refused():
    new = discord.Permissions.all().value + 1  # A bit above every known permission.
    new = 1 << new.bit_length()
    role = party(party=str(new))
    assert role_rules.danger(role) == "it grants unknown permissions"
