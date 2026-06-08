import asyncio
import aiosqlite


async def main():
    async with aiosqlite.connect("leiloes.db") as db:
        async with db.execute("SELECT url, erro FROM jobs WHERE status='revisão'") as c:
            rows = await c.fetchall()
    print(f"{len(rows)} jobs em revisão:\n")
    for url, erro in rows:
        print(f"  {erro or '(sem erro)'}\n  {url}\n")


asyncio.run(main())
