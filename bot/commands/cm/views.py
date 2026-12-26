"""Short-lived private workflows and restart-safe public entry points."""

from functools import partial

import discord

from .render import pages


class Panel(discord.ui.View):
    def __init__(self, persistent=False):
        super().__init__(timeout=None if persistent else 600)

    def button(self, title, callback, *, key=None, danger=False, disabled=False):
        b = discord.ui.Button(
            label=title,
            custom_id=key,
            disabled=disabled,
            style=discord.ButtonStyle.danger if danger else discord.ButtonStyle.primary,
        )
        b.callback = callback
        self.add_item(b)
        return self

    def choose(self, title, options, callback):
        select = discord.ui.Select(
            placeholder=title,
            options=[
                discord.SelectOption(label=text[:100], value=value) for value, text in options
            ],
        )

        async def chosen(i):
            await callback(i, select.values[0])

        select.callback = chosen
        self.add_item(select)
        return self

    def member(self, title, callback, *, minimum=1, maximum=1):
        select = discord.ui.UserSelect(placeholder=title, min_values=minimum, max_values=maximum)

        async def chosen(i):
            if maximum == 1:
                await callback(i, select.values[0])
            else:
                await callback(i, " ".join(str(member.id) for member in select.values))

        select.callback = chosen
        self.add_item(select)
        return self


class Form(discord.ui.Modal):
    def __init__(self, title, fields, callback):
        super().__init__(title=title, timeout=600)
        self.callback = callback
        for label, placeholder in fields:
            self.add_item(
                discord.ui.TextInput(
                    label=label[:45],
                    placeholder=placeholder[:100],
                    max_length=300,
                    style=discord.TextStyle.paragraph,
                )
            )

    async def on_submit(self, i):
        await self.callback(i, *[x.value.strip() for x in self.children])


async def send(i, text, view=None):
    kwargs = dict(ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    if view is not None:
        kwargs["view"] = view
    if i.response.is_done():
        return await i.followup.send(text, **kwargs)
    return await i.response.send_message(text, **kwargs)


async def show(i, lines, view=None):
    chunks = list(pages(lines))
    if len(chunks) == 1:
        return await send(i, chunks[0], view)

    async def page(interaction, index):
        v = Panel()
        if index:
            v.button("Previous", partial(page, index=index - 1))
        if index + 1 < len(chunks):
            v.button("Next", partial(page, index=index + 1))
        await interaction.response.edit_message(content=chunks[index], view=v)

    nav = Panel().button("Next", partial(page, index=1))
    await send(i, chunks[0], nav)
    if view:
        await send(i, "Actions", view)


async def race_picker(i, users, n, callback, orders=()):
    options = []
    from itertools import permutations

    for p in permutations(range(len(users))):
        options.append(
            ("".join(str(x + 1) for x in p), " → ".join(f"{x + 1}. {users[x][:25]}" for x in p))
        )

    async def choose(j, value):
        updated = (*orders, value)
        if len(updated) == n:
            await callback(j, "races " + " ".join(updated))
        else:
            await race_picker(j, users, n, callback, updated)

    await send(
        i,
        f"Race {len(orders) + 1} of {n} · Select best to worst",
        Panel().choose("Finish order", options, choose),
    )
