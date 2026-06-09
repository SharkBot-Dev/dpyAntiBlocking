import logging

import discord
from discord.ext import commands
import asyncio
import functools
import inspect
import types
from typing import Any, Callable, Type

_log = logging.getLogger(__name__)
MISSING = discord.utils.MISSING


async def _call_blocking_callback(
    func: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    loop = asyncio.get_running_loop()
    call = functools.partial(func, *args, **kwargs)
    result = await loop.run_in_executor(None, call)
    if inspect.isawaitable(result):
        return await result
    return result


def _wrap_blocking_callback(func: Callable[..., Any]) -> Callable[..., Any]:
    if asyncio.iscoroutinefunction(func):
        return func

    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        return await _call_blocking_callback(func, *args, **kwargs)

    globalns = dict(func.__globals__)
    globalns['_call_blocking_callback'] = _call_blocking_callback
    wrapped = types.FunctionType(
        wrapped.__code__,
        globalns,
        name=func.__name__,
        argdefs=wrapped.__defaults__,
        closure=wrapped.__closure__,
    )
    functools.update_wrapper(wrapped, func)
    return wrapped


class AntiBlockCommand(commands.Command):
    def __init__(self, func: Callable[..., Any], /, **kwargs: Any):
        super().__init__(_wrap_blocking_callback(func), **kwargs)


class AntiBlockGroup(commands.Group):
    def __init__(self, func: Callable[..., Any], /, **kwargs: Any):
        super().__init__(_wrap_blocking_callback(func), **kwargs)


class AntiBlockHybridCommand(commands.HybridCommand):
    def __init__(self, func: Callable[..., Any], /, *args: Any, **kwargs: Any):
        super().__init__(_wrap_blocking_callback(func), *args, **kwargs)


class AntiBlockHybridGroup(commands.HybridGroup):
    def __init__(self, *args: Any, **kwargs: Any):
        if args:
            args = (_wrap_blocking_callback(args[0]), *args[1:])
        super().__init__(*args, **kwargs)


class AntiBlockAppCommand(discord.app_commands.Command):
    def __init__(self, *, callback: Callable[..., Any], **kwargs: Any):
        super().__init__(callback=_wrap_blocking_callback(callback), **kwargs)


def _app_command_description(func: Callable[..., Any], description: Any) -> Any:
    if description is not MISSING:
        return description

    doc = None if func.__doc__ is None else func.__doc__.strip()
    return '...' if not doc else doc.split('\n', 1)[0][:100]


def app_command(
    *,
    name: Any = MISSING,
    description: Any = MISSING,
    nsfw: bool = False,
    auto_locale_strings: bool = True,
    extras: Any = MISSING,
) -> Callable[[Callable[..., Any]], AntiBlockAppCommand]:
    def decorator(func: Callable[..., Any]) -> AntiBlockAppCommand:
        return AntiBlockAppCommand(
            name=name if name is not MISSING else func.__name__,
            description=_app_command_description(func, description),
            callback=func,
            parent=None,
            nsfw=nsfw,
            auto_locale_strings=auto_locale_strings,
            extras=extras,
        )

    return decorator


def patch_app_commands() -> None:
    if not hasattr(discord.app_commands, '_dpyantiblock_original_command'):
        discord.app_commands._dpyantiblock_original_command = discord.app_commands.command
    discord.app_commands.command = app_command


class AntiBlockCommandTree(discord.app_commands.CommandTree):
    def command(
        self,
        *,
        name: Any = MISSING,
        description: Any = MISSING,
        nsfw: bool = False,
        guild: Any = MISSING,
        guilds: Any = MISSING,
        auto_locale_strings: bool = True,
        extras: Any = MISSING,
    ) -> Callable[[Callable[..., Any]], AntiBlockAppCommand]:
        def decorator(func: Callable[..., Any]) -> AntiBlockAppCommand:
            command = AntiBlockAppCommand(
                name=name if name is not MISSING else func.__name__,
                description=_app_command_description(func, description),
                callback=func,
                nsfw=nsfw,
                parent=None,
                auto_locale_strings=auto_locale_strings,
                extras=extras,
            )
            self.add_command(command, guild=guild, guilds=guilds)
            return command

        return decorator


class AntiBlockMixin:
    def __init__(self, *args: Any, blocking_event: bool = True, **options: Any):
        self.blocking_event = blocking_event
        super().__init__(*args, **options)

    async def _run_sync_event(
        self,
        func: Callable[..., Any],
        event_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        try:
            call = functools.partial(func, *args, **kwargs)
            result = await self.loop.run_in_executor(None, call)
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            pass
        except Exception:
            try:
                await self.on_error(event_name, *args, **kwargs)
            except asyncio.CancelledError:
                pass

    def _schedule_sync_event(
        self,
        func: Callable[..., Any],
        event_name: str,
        *args: Any,
        **kwargs: Any,
    ) -> asyncio.Task:
        wrapped = self._run_sync_event(func, event_name, *args, **kwargs)
        return self.loop.create_task(wrapped, name=f'discord.py: {event_name}')

    def event(self, func: Callable[..., Any], /) -> Callable[..., Any]:
        if not self.blocking_event and not asyncio.iscoroutinefunction(func):
            raise TypeError('event registered must be a coroutine function')

        setattr(self, func.__name__, func)
        _log.debug('%s has successfully been registered as an event', func.__name__)
        return func

    def dispatch(self, event: str, /, *args: Any, **kwargs: Any) -> None:
        _log.debug('Dispatching event %s', event)
        method = 'on_' + event

        listeners = self._listeners.get(event)
        if listeners:
            removed = []
            for i, (future, condition) in enumerate(listeners):
                if future.cancelled():
                    removed.append(i)
                    continue

                try:
                    result = condition(*args)
                except Exception as exc:
                    future.set_exception(exc)
                    removed.append(i)
                else:
                    if result:
                        if len(args) == 0:
                            future.set_result(None)
                        elif len(args) == 1:
                            future.set_result(args[0])
                        else:
                            future.set_result(args)
                        removed.append(i)

            if len(removed) == len(listeners):
                self._listeners.pop(event)
            else:
                for idx in reversed(removed):
                    del listeners[idx]

        try:
            coro = getattr(self, method)
        except AttributeError:
            pass
        else:
            if not self.blocking_event or inspect.iscoroutinefunction(coro):
                self._schedule_event(coro, method, *args, **kwargs)
            else:
                self._schedule_sync_event(coro, method, *args, **kwargs)


class AntiBlockClient(AntiBlockMixin, discord.Client):
    pass


class AntiBlockBot(AntiBlockMixin, commands.Bot):
    def __init__(
        self,
        *args: Any,
        tree_cls: Type[discord.app_commands.CommandTree[Any]] = AntiBlockCommandTree,
        **options: Any,
    ):
        super().__init__(*args, tree_cls=tree_cls, **options)

    def command(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault('cls', AntiBlockCommand)
        return super().command(*args, **kwargs)

    def group(self, *args: Any, **kwargs: Any) -> Any:
        kwargs.setdefault('cls', AntiBlockGroup)
        return super().group(*args, **kwargs)

    def hybrid_command(
        self,
        name: Any = MISSING,
        with_app_command: bool = True,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        def decorator(func: Callable[..., Any]) -> AntiBlockHybridCommand:
            kwargs.setdefault('parent', self)
            result = AntiBlockHybridCommand(
                func,
                name=name,
                *args,
                with_app_command=with_app_command,
                **kwargs,
            )
            self.add_command(result)
            return result

        return decorator

    def hybrid_group(
        self,
        name: Any = MISSING,
        with_app_command: bool = True,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        def decorator(func: Callable[..., Any]) -> AntiBlockHybridGroup:
            kwargs.setdefault('parent', self)
            result = AntiBlockHybridGroup(
                func,
                name=name,
                *args,
                with_app_command=with_app_command,
                **kwargs,
            )
            self.add_command(result)
            return result

        return decorator


patch_app_commands()
