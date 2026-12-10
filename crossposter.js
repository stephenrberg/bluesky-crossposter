const puppeteer = require('/usr/local/lib/node_modules/puppeteer');
const fs = require('fs');
const path = require('path');
const os = require('os');

(async () => {
  const inputData = JSON.parse(process.argv[2]);
  let { text, reply_id, quote_id, media, embed_url, bsky_thumb_url } = inputData;

  const browser = await puppeteer.launch({
    headless: true,
    args: [
      '--no-sandbox', 
      '--disable-setuid-sandbox', 
      '--disable-dev-shm-usage',        // *** CRITICAL OOM FIX: Avoids temporary partition memory drops ***
      '--disable-gpu', 
      '--disable-software-rasterizer',
      '--mute-audio',
      '--js-flags="--max-old-space-size=512"', // Strict limit constraints on active V8 memory footprint
      '--memory-pressure-threshold-ms=1',    // Forces real-time system garbage collection sweeps
      '--no-zygote',
      '--no-first-run'
    ]
  });

  const page = await browser.newPage();
  await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36');

  let interceptedTweetId = null;
  page.on('response', async (response) => {
    const url = response.url();
    if (url.includes('CreateTweet') && response.request().method() === 'POST') {
      try {
        const textData = await response.text();
        const parsed = JSON.parse(textData);
        interceptedTweetId = parsed?.data?.create_tweet?.tweet_results?.result?.rest_id;
      } catch (err) {}
    }
  });

  let tempDownloadedFile = null;

  const EDITOR_SELECTOR = '[data-testid="tweetTextarea_0"], [data-testid^="tweetTextarea"], div[role="textbox"][contenteditable="true"], textarea';

  // Focuses the last visible composer (the modal sits on top of the inline one on /compose/post)
  async function focusEditor(pg) {
    const handles = await pg.$$(EDITOR_SELECTOR);
    for (const handle of handles.reverse()) {
      if (await handle.boundingBox()) {
        await handle.focus();
        return;
      }
    }
    throw new Error('No visible composer editor found.');
  }

  async function waitForAttachmentPreview(pg) {
    try {
      await pg.waitForSelector('[data-testid="attachments"], img[src^="blob:"], video[src^="blob:"]', { timeout: 15000 });
    } catch (err) {
      console.error('Attachment preview selector not found; continuing after a fixed delay.');
    }
    await new Promise(resolve => setTimeout(resolve, 3000));
  }

  // Clicks the enabled "Post" button inside the composer that currently has focus; throws if it can't
  async function clickPost(pg) {
    for (let attempt = 0; attempt < 60; attempt++) {
      const clicked = await pg.evaluate(() => {
        const isPost = el => ['tweetButtonInline', 'tweetButton'].includes(el.getAttribute('data-testid')) || el.textContent.trim() === 'Post';
        const isDisabled = el => el.disabled || el.getAttribute('aria-disabled') === 'true';
        let node = document.activeElement;
        while (node && node !== document.body) {
          const btn = Array.from(node.querySelectorAll('button, [role="button"]')).find(isPost);
          if (btn) {
            if (isDisabled(btn)) return false;
            btn.click();
            return true;
          }
          node = node.parentElement;
        }
        return false;
      });
      if (clicked) return;
      await new Promise(resolve => setTimeout(resolve, 500));
    }

    // Last resort: X's keyboard shortcut for submitting the composer
    console.error('Post button not clickable; trying Ctrl+Enter shortcut.');
    await focusEditor(pg);
    await pg.keyboard.down('Control');
    await pg.keyboard.press('Enter');
    await pg.keyboard.up('Control');
  }

  // Closes the hashtag/mention autocomplete dropdown that otherwise covers the composer and swallows clicks
  async function closeTypeahead(pg) {
    await pg.keyboard.type(' ');
    await new Promise(resolve => setTimeout(resolve, 1000));
  }

  // Logs what the page actually shows and saves a screenshot to the mounted /db folder when available
  async function dumpDiagnostics(pg, label) {
    try {
      const title = await pg.title();
      const bodyText = await pg.evaluate(() => (document.body ? document.body.innerText : '').replace(/\s+/g, ' ').slice(0, 500));
      console.error(`[diag:${label}] url=${pg.url()} title="${title}" body="${bodyText}"`);
      const editors = await pg.evaluate(() => Array.from(document.querySelectorAll('[role="textbox"], [contenteditable="true"], textarea, [data-testid*="extarea"]'))
        .slice(0, 10).map(el => `<${el.tagName.toLowerCase()} testid="${el.getAttribute('data-testid')}" role="${el.getAttribute('role')}" contenteditable="${el.getAttribute('contenteditable')}">`).join(' '));
      console.error(`[diag:${label}] editor candidates: ${editors || 'none'}`);
      const dir = fs.existsSync('/db') ? '/db' : '.';
      const shot = path.join(dir, `twitter_debug_${label}.png`);
      await pg.screenshot({ path: shot, fullPage: false });
      console.error(`[diag:${label}] screenshot saved to ${shot}`);
    } catch (diagErr) {
      console.error(`[diag:${label}] failed to capture diagnostics:`, diagErr.message);
    }
  }

  try {
    const rawCookies = JSON.parse(fs.readFileSync('./cookies.json', 'utf8'));
    
    // Accepts both Puppeteer's page.cookies() output and browser-extension exports (EditThisCookie / Cookie-Editor)
    const sameSiteMap = { strict: 'Strict', lax: 'Lax', no_restriction: 'None', none: 'None' };
    const nowSec = Date.now() / 1000;
    const cookies = rawCookies
      .filter(c => c && c.name && c.value !== undefined && /(^|\.)(x|twitter)\.com$/.test((c.domain || '').replace(/^\./, '')))
      .map(c => {
        const cookie = {
          name: c.name,
          value: String(c.value),
          domain: c.domain,
          path: c.path || '/',
          httpOnly: !!c.httpOnly,
          secure: c.secure !== false
        };
        const expires = c.expires !== undefined ? c.expires : c.expirationDate;
        if (typeof expires === 'number' && expires > 0) cookie.expires = expires;
        const sameSite = sameSiteMap[String(c.sameSite || '').toLowerCase()];
        if (sameSite) cookie.sameSite = sameSite;
        return cookie;
      })
      .filter(c => c.expires === undefined || c.expires > nowSec);

    console.error(`Loaded ${cookies.length} cookies. auth_token: ${cookies.some(c => c.name === 'auth_token')}, ct0: ${cookies.some(c => c.name === 'ct0')}`);
    if (!cookies.some(c => c.name === 'auth_token') || !cookies.some(c => c.name === 'ct0')) {
      throw new Error('AUTH_EXPIRED: cookies.json is missing auth_token or ct0. Re-export cookies from a logged-in browser.');
    }

    await page.setCookie(...cookies);

    // --- DOWNLOAD PROXIED IMAGE WORKAROUND ---
    if ((!media || media.length === 0) && embed_url && bsky_thumb_url) {
      const lowerUrl = embed_url.toLowerCase();
      if (lowerUrl.includes('serializd.com') || lowerUrl.includes('goodreads.com')) {
        console.error(`Broken card wrapper targeted (${embed_url}). Triggering image asset injection proxy...`);
        try {
          const response = await fetch(bsky_thumb_url);
          if (response.ok) {
            const buffer = Buffer.from(await response.arrayBuffer());
            const tempPath = path.join(os.tmpdir(), `proxy_card_${Date.now()}.jpg`);
            fs.writeFileSync(tempPath, buffer);
            tempDownloadedFile = tempPath;
            
            // Explicitly force media array assignment up front
            media = [tempPath];
            console.error(`Staged local backup file layout mirror at: ${tempPath}`);
          }
        } catch (fetchErr) {
          console.error('Failed to download card proxy preview thumbnail:', fetchErr);
        }
      }
    }

    if (reply_id) {
        await page.goto(`https://x.com/i/status/${reply_id}`, { waitUntil: 'networkidle2' });
        let completeText = text + (quote_id ? ` \nhttps://x.com/i/status/${quote_id}` : '');

        const placeholderSelector = '[data-testid="inlineReply_entry_container"], div[role="progressbar"] + div';
        await page.waitForSelector(`${placeholderSelector}, ${EDITOR_SELECTOR}`, { timeout: 15000 });
        
        if (await page.$(placeholderSelector)) {
            await page.click(placeholderSelector);
            await new Promise(resolve => setTimeout(resolve, 1500));
        }
        
        await page.waitForSelector(EDITOR_SELECTOR);
        await focusEditor(page);
        await page.keyboard.type(completeText, { delay: 50 });
        await closeTypeahead(page);

        // MEDIA ATTACHMENT LOOP (REPLY)
        if (media && media.length > 0) {
          const fileInputSelector = 'input[type="file"], input[data-testid="fileInput"]';
          await page.waitForSelector(fileInputSelector, { timeout: 15000 });
          const fileInput = await page.$(fileInputSelector);
          const absolutePaths = media.map(p => path.resolve(p));
          
          console.error("Attaching media file packages to reply frame:", absolutePaths);
          await fileInput.uploadFile(...absolutePaths); // Injects file stream context
          
          // Force a state update listener change event inside Twitter's DOM structure
          await fileInput.evaluate(upload => upload.dispatchEvent(new Event('change', { bubbles: true })));
          
          const hasVideo = absolutePaths.some(p => p.toLowerCase().endsWith('.mp4') || p.toLowerCase().endsWith('.mov'));
          if (hasVideo) {
             console.error("Video detected. Holding execution window for 45 seconds to guarantee background data chunks transfer safely...");
             await new Promise(resolve => setTimeout(resolve, 45000)); 
          } else {
             await waitForAttachmentPreview(page);
          }
        }

        await focusEditor(page);
        await clickPost(page);
    } 
    else {
        await page.goto('https://x.com/home', { waitUntil: 'domcontentloaded' });
        try {
          await page.waitForSelector(EDITOR_SELECTOR, { timeout: 45000 });
        } catch (homeErr) {
          console.error(`Composer not found on /home (url: ${page.url()}). Retrying via /compose/post...`);
          await dumpDiagnostics(page, 'home');
          await page.goto('https://x.com/compose/post', { waitUntil: 'domcontentloaded' });
          await page.waitForSelector(EDITOR_SELECTOR, { timeout: 45000 });
        }
        await focusEditor(page);
        await page.keyboard.type(text + (quote_id ? ` \nhttps://x.com/i/status/${quote_id}` : ''), { delay: 50 });
        await closeTypeahead(page);

        // MEDIA ATTACHMENT LOOP (PRIMARY POST)
        if (media && media.length > 0) {
          const fileInputSelector = 'input[type="file"], input[data-testid="fileInput"]';
          await page.waitForSelector(fileInputSelector, { timeout: 15000 });
          const fileInput = await page.$(fileInputSelector);
          const absolutePaths = media.map(p => path.resolve(p));
          
          console.error("Attaching media file packages to primary compose frame:", absolutePaths);
          await fileInput.uploadFile(...absolutePaths); // Injects file stream context
          
          // Force a state update listener change event inside Twitter's DOM structure
          await fileInput.evaluate(upload => upload.dispatchEvent(new Event('change', { bubbles: true })));
          
          const hasVideo = absolutePaths.some(p => p.toLowerCase().endsWith('.mp4') || p.toLowerCase().endsWith('.mov'));
          if (hasVideo) {
             console.error("Video detected. Holding execution window for 45 seconds to guarantee background data chunks transfer safely...");
             await new Promise(resolve => setTimeout(resolve, 45000));
          } else {
             await waitForAttachmentPreview(page);
          }
        }

        await focusEditor(page);
        await clickPost(page);
    }

    for (let check = 0; check < 40; check++) {
      if (interceptedTweetId) break;
      await new Promise(resolve => setTimeout(resolve, 500));
    }

    const updatedCookies = await page.cookies();
    fs.writeFileSync('./cookies.json', JSON.stringify(updatedCookies, null, 2));

    console.log(interceptedTweetId || `fallback_${Date.now()}`);

  } catch (error) {
    await dumpDiagnostics(page, 'failure');
    console.error('Execution failure:', error);
    process.exit(1);
  } finally {
    if (tempDownloadedFile && fs.existsSync(tempDownloadedFile)) {
      try {
        fs.unlinkSync(tempDownloadedFile);
        console.error('Cleaned up temporary proxy card file.');
      } catch (cleanupErr) {
        console.error('Failed to clean up temp file:', cleanupErr);
      }
    }
    await browser.close();
  }
})();