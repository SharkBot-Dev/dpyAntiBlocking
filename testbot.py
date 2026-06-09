import discord
from discord.ext import commands
import dpyantiblock
import asyncio
import time
import dotenv
import os

dotenv.load_dotenv()

bot = dpyantiblock.AntiBlockBot(command_prefix="t!", intents=discord.Intents.all(), member_cache_flags=discord.MemberCacheFlags.none(), chunk_guilds_at_startup=False)

@bot.command(name="sync_test")
def sync_func_cmd(ctx: commands.Context):
    time.sleep(10)

    asyncio.run_coroutine_threadsafe(ctx.send("同期関数を実行しました！"), bot.loop)

@bot.command(name="async_test")
async def async_func_cmd(ctx: commands.Context):
    await ctx.send("非同期関数を実行しました！")

@bot.event
def on_ready():
    time.sleep(10)

    print("OK!")

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    
    if message.content == "非同期":
        await message.reply("非同期イベントを受け取りました！")

    await bot.process_commands(message)

bot.run(os.getenv("TOKEN"))