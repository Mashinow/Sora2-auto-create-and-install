import asyncio
import json
import os
import time
from datetime import datetime

import requests
from playwright.async_api import async_playwright, Page
from playwright_stealth import Stealth
from constants import PATHS, FOLDER_VID_COUNT


async def set_video_duration(page: Page):
    button = await page.wait_for_selector(
        "button.justify-center.bg-token-bg-composer-button svg path[d^='M14.5 5a2 2']",
        timeout=15000
    )
    await button.click()
    await asyncio.sleep(0.5)
    duration_item = await page.wait_for_selector(
        "div[role='menuitem']:has-text('Duration')",
        timeout=10000
    )
    await duration_item.click()
    option_15s = await page.wait_for_selector(
        "span.truncate:text('15 seconds')",
        timeout=10000
    )
    await asyncio.sleep(0.5)
    await option_15s.click()


def prompt_correct(text):
    text = text + '. Не накладывай текст поверх видео.'
    return text


async def type_text_like_paste(page, prompts: list):
    await set_video_duration(page)
    textarea = await page.wait_for_selector(
        'textarea[placeholder="Describe your video..."]',
        timeout=15000
    )
    task_ids = []
    for text in prompts:
        text = prompt_correct(text)
        while True:
            await textarea.click()
            await asyncio.sleep(0.5)
            await textarea.fill(text)

            await asyncio.sleep(2)
            button = await page.wait_for_selector(
                'button:has(span.sr-only:text("Create video"))',
                timeout=10000
            )
            await button.click()

            async with page.expect_response("https://sora.chatgpt.com/backend/nf/create") as response_info:
                response = await response_info.value
                data = await response.json()
                if 'error' in data:
                    print(f'Find error: {data}')
                    await asyncio.sleep(20)
                    continue
                else:
                    print(data)
                    task_ids.append(data['id'])
                    break
        await asyncio.sleep(8)
    print("Текст успешно введён и отправлен.")
    return task_ids


async def wait_sora_result(page: Page, task_ids: list, part: int):
    drafts_url = "https://sora.chatgpt.com/backend/project_y/profile/drafts"
    pending_url = "https://sora.chatgpt.com/backend/nf/pending"
    task_copy = task_ids.copy()
    urls = {}
    gen_urls = []
    print('start wait sora result')
    while True:
        async with page.expect_response(
                lambda r: r.url.startswith(drafts_url) or r.url.startswith(pending_url),
                timeout=300_000) as response_info:
            response = await response_info.value
            data = await response.json()
            if response.url.startswith(pending_url):
                if len(data) == 0:
                    continue
                for task in data:
                    if task['id'] in task_ids:
                        task_progress = task['progress_pct']
                        if task_progress is None:
                            task_progress = 0
                        c_task = task['id']
                        print(f'{c_task} progress = {task_progress:.2f}')
            else:
                for item in data.get('items', []):
                    if item['task_id'] in task_ids:
                        cur_task = item['task_id']
                        if 'downloadable_url' not in item:
                            print(f'Bad prompt {cur_task}, skip')
                        else:
                            url = item['downloadable_url']
                            index = task_copy.index(cur_task)
                            video_index = index+1 + (part-1)*2
                            urls[video_index] = url
                            print(f'{cur_task} successful')
                            gen_urls.append(item['id'])
                        task_ids.remove(cur_task)

                        if len(task_ids) == 0:
                            for vid_id in gen_urls:
                                move_url = f'https://sora.chatgpt.com/d/{vid_id}'
                                new_page = await page.context.new_page()
                                await new_page.goto(move_url)
                                await new_page.wait_for_timeout(2000)
                                await new_page.close()
                            return urls


def download_video(url, filename):
    try:
        response = requests.get(url, stream=True)
        response.raise_for_status()
        with open(filename, 'wb') as file:
            for chunk in response.iter_content(chunk_size=8192):
                file.write(chunk)
        print(f"Видео успешно скачано: {filename}")
    except requests.exceptions.RequestException as e:
        print(f"Ошибка при скачивании: {e}")


async def create_sora_videos():
    folder_name = datetime.now().strftime("%d%m")
    folder_path = os.path.join(PATHS.sora_videos, folder_name)
    os.makedirs(folder_path, exist_ok=True)
    for i in range(1, FOLDER_VID_COUNT+1):
        subfolder = os.path.join(folder_path, str(i))
        os.makedirs(subfolder, exist_ok=True)
        if not os.listdir(subfolder):
            break
    else:
        print("Все Sora видео скачаны.")
        return True

    last_folder = i
    if os.path.isfile(PATHS.prompts + folder_name + f'/{i+1}.json'):
        cur_videos = [str(i), str(i+1)]
    else:
        cur_videos = [str(i), str(i)]
    tasks = []
    for cur_video in cur_videos:
        print(f'Текущее видео: {cur_video}')
        with open(PATHS.prompts + folder_name + f'/{cur_video}.json', 'rb') as file:
            data = json.load(file)
        prompts = data['prompts']
        tasks.append(prompts)

    user_data1 = os.path.join(PATHS.res, 'cookie1.json')
    user_data2 = os.path.join(PATHS.res, 'cookie2.json')

    try:
        results = await asyncio.gather(
            sora_worker(tasks[0], user_data1, 1),
            sora_worker(tasks[1], user_data2, 2),
        )
    except Exception as e:
        print(e)
        return

    for part, urls in enumerate(results, start=1):
        part_path = os.path.join(folder_path, str(last_folder) if part == 1 else str(last_folder+1))
        os.makedirs(part_path, exist_ok=True)

        for key, value in urls.items():
            vid_id = key if part == 1 else key - 2
            video_name = f'{vid_id}.mp4'
            full_path = os.path.join(part_path, video_name)
            download_video(value, full_path)
    print("✅ Все видео успешно созданы!")
    return False


async def sora_worker(prompts, user_data, part: int):
    with open(user_data, "r", encoding="utf-8") as f:
        js_data = json.load(f)
        chrome_cookies = js_data[0]
        user_agent = js_data[1]
    playwright_cookies = []
    for c in chrome_cookies:
        same_site = c.get("sameSite", "Lax")
        if same_site == 'no_restriction' or same_site == 'unspecified':
            same_site = 'None'
        else:
            same_site = same_site.capitalize()
        playwright_cookies.append({
            "name": c["name"],
            "value": c["value"],
            "domain": c.get("domain") or "example.com",
            "path": c.get("path", "/"),
            "expires": c.get("expirationDate", -1),
            "httpOnly": c.get("httpOnly", False),
            "secure": c.get("secure", False),
            "sameSite": same_site,
        })

    # Используем Stealth, чтобы браузер выглядел максимально "человечно"
    async with Stealth().use_async(async_playwright()) as p:
        browser = await p.chromium.launch(headless=False, slow_mo=100)
        context = await browser.new_context(user_agent=user_agent)
        await context.add_cookies(playwright_cookies)
        page = await context.new_page()
        await page.goto("https://sora.com/")

        task_ids = await type_text_like_paste(page, prompts)
        urls = await wait_sora_result(page, task_ids, part)
        await browser.close()
        return urls


if __name__ == '__main__':
    asyncio.run(create_sora_videos())
