const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "..", "preview.html"), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const controls = {addEventListener() {}};
function node(tagName) {
  return {
    tagName, children: [], className: "",
    append(...children) { this.children.push(...children); },
    hasChildNodes() { return this.children.length > 0; },
    addEventListener() {},
    classList: {add() {}},
  };
}
const {twitterText, mastodonText, displayLinkLabel, relativeTime, instagramTime, threadsDisplayText, card} = vm.runInNewContext(
  `${script}\n({twitterText, mastodonText, displayLinkLabel, relativeTime, instagramTime, threadsDisplayText, card})`, {
  document: {
    getElementById: () => controls,
    createElement: node,
    createTextNode: text => ({tagName: "#text", textContent: text}),
    createDocumentFragment: () => node("#fragment"),
  },
  location: {origin: "http://localhost"},
  URL,
  });

test("hides the matching card URL at the end of X text", () => {
  const url = "https://example.com/review/";
  const card = {url};
  assert.equal(twitterText(`Review\n#one #two #three ${url}`, card), "Review\n#one #two #three");
  assert.equal(twitterText(`Review\n${url}\n`, card), "Review");
  assert.equal(twitterText(url, card), "");
});

test("keeps other URLs and text without a matching card", () => {
  const url = "https://example.com/review/";
  const card = {url};
  assert.equal(twitterText(`Read ${url} now`, card), `Read ${url} now`);
  assert.equal(twitterText("Read https://example.com/other", card), "Read https://example.com/other");
  assert.equal(twitterText(`Read ${url}`, null), `Read ${url}`);
});

test("moves only a trailing standalone hashtag block into Mastodon chips", () => {
  const text = "Review #inline\n\nhttps://example.com/review\n\n#Film #NowWatching #映画";
  const result = mastodonText(text);
  assert.equal(result.text, "Review #inline\n\nhttps://example.com/review");
  assert.equal(result.tags.join(" "), "#Film #NowWatching #映画");
  assert.equal(mastodonText("Review #inline remains here").text, "Review #inline remains here");
  assert.equal(mastodonText("Review\n#Film, #TV").tags.length, 0);
  assert.equal(mastodonText("#Film").tags.join(" "), "#Film");
});

test("formats Mastodon links and relative timestamps", () => {
  assert.equal(displayLinkLabel("https://letterboxd.com/stephenrberg/film/example", "mastodon"),
    "letterboxd.com/stephenrberg/fi…");
  assert.equal(displayLinkLabel("http://example.com/", "mastodon"), "example.com/");
  const now = Date.parse("2026-12-27T00:00:00Z");
  assert.equal(relativeTime(new Date(now - 22 * 3600000), now), "22h");
  assert.equal(relativeTime(new Date(now - 2 * 60000), now), "2m");
  assert.equal(relativeTime(new Date(now + 60000), now), null);
});

test("formats URL labels for media posts on X, Mastodon and Threads", () => {
  const url = "https://www.serializd.com/review/99450633";
  assert.equal(displayLinkLabel(url, "twitter"), "serializd.com/review/99450633");
  assert.equal(displayLinkLabel(url, "mastodon"), "serializd.com/review/99450633");
  assert.equal(displayLinkLabel(url, "threads"), "serializd.com/revie…");
  assert.equal(displayLinkLabel("https://www2.example.com/", "twitter"), "www2.example.com/");
});

test("shows the Threads topic before a standalone URL without duplicating it", () => {
  const text = "Review\n\nhttps://www.serializd.com/review/99450633";
  assert.equal(threadsDisplayText(text, "Serializd"),
    "Review\n\nSerializd\n\nhttps://www.serializd.com/review/99450633");
  assert.equal(threadsDisplayText(text, null), text);
  assert.equal(threadsDisplayText("Review\n\nSerializd", "Serializd"), "Review\n\nSerializd");
  assert.equal(threadsDisplayText("Review", "TV"), "Review\n\nTV");
});

test("renders Tumblr photo posts once, before the caption, as a link", () => {
  const url = "https://example.com/review";
  const item = {
    platform: "tumblr", handle: "example", display_name: "Source name",
    created_at: "2026-01-01T00:00:00Z", text: `Review\n[${url}](${url})`,
    url, media: ["https://example.com/image.jpg"],
    link_card: {url, title: "Duplicate card"}, tags: ["film"], raw: {method: "create_photo"},
  };
  const post = card(item).children[0];
  assert.equal(post.children[0].children[1].children[0].textContent, "example");
  const content = post.children[1];
  assert.equal(content.children.map(child => child.className).join(","), "media,text,tags");
  const imageLink = content.children[0].children[0];
  assert.equal(imageLink.tagName, "a");
  assert.equal(imageLink.href, url);
  assert.equal(imageLink.children[0].tagName, "img");
  assert.equal(imageLink.children[0].src, item.media[0]);
});

test("does not invent Tumblr link cards or wrap unrelated media", () => {
  const item = {
    platform: "tumblr", created_at: "2026-01-01T00:00:00Z",
    text: "Post", media: ["https://example.com/image.jpg", "https://example.com/movie.mp4"],
    link_card: {url: "https://example.com/review", title: "Unposted card"}, raw: {},
  };
  const content = card(item).children[0].children[1];
  assert.equal(content.children.map(child => child.className).join(","), "media,text");
  assert.equal(content.children[0].children[0].tagName, "img");
  assert.equal(content.children[0].children[1].tagName, "video");
  item.url = "javascript:alert(1)";
  const unsafe = card(item).children[0].children[1];
  assert.equal(unsafe.children[0].children[0].tagName, "img");
  item.url = "https://example.com/review";
  item.text = item.url;
  item.media = [];
  const textOnly = card(item).children[0].children[1];
  assert.equal(textOnly.children.map(child => child.className).join(","), "text");
});

test("renders Instagram media before its caption and timestamp without a link card", () => {
  const url = "https://example.com/review";
  const item = {
    platform: "instagram", handle: "example", display_name: "Source name",
    created_at: "2026-01-01T00:00:00Z", text: "Caption #film", url,
    media: ["https://example.com/portrait.jpg", "https://example.com/square.jpg"],
    link_card: {url, title: "Not an Instagram card"}, raw: {},
  };
  const post = card(item).children[0];
  const identity = post.children[0].children[1];
  assert.equal(identity.children.length, 1);
  assert.equal(identity.children[0].textContent, "example");
  const content = post.children[1];
  assert.equal(content.children.map(child => child.className).join(","), "media,text,post-timestamp");
  assert.equal(content.children[0].children.length, 2);
  assert.equal(content.children[1].children[0].textContent, "example ");
  assert.ok(content.children[2].title);
});

test("formats Instagram relative timestamps", () => {
  const now = Date.parse("2026-12-27T00:00:00Z");
  assert.equal(instagramTime(new Date(now - 4 * 3600000), now),
    new Intl.RelativeTimeFormat(undefined, {numeric: "always"}).format(-4, "hour"));
  assert.equal(instagramTime(new Date(now - 30000), now), "just now");
  assert.equal(instagramTime(new Date(now + 60000), now), null);
});

test("checkboxes filter both layouts and URL previews send only selected platforms", async () => {
  const checkboxes = [...html.matchAll(/name="platform" value="([^"]+)" checked/g)]
    .map(match => ({value: match[1], checked: true}));
  assert.equal(checkboxes.length, 6);
  const elements = {};
  for (const id of ["count", "replay", "url", "preview-url", "platforms", "group", "status", "results"]) {
    elements[id] = node("div");
    elements[id].events = {};
    elements[id].addEventListener = function(event, listener) { this.events[event] = listener; };
  }
  elements.platforms.querySelectorAll = () => checkboxes.filter(input => input.checked);
  elements.results.replaceChildren = function() { this.children = []; };
  elements.group.checked = false;
  elements.url.value = "https://bsky.app/profile/example.com/post/123";
  const requests = [];
  const page = vm.runInNewContext(`${script}\n({
    setItems(value) { items = value; }, render, previewUrl
  })`, {
    document: {
      getElementById: id => elements[id],
      createElement: node,
      createTextNode: text => ({tagName: "#text", textContent: text}),
      createDocumentFragment: () => node("#fragment"),
    },
    fetch: async (url, options) => {
      requests.push({url, body: JSON.parse(options.body)});
      return {ok: true, json: async () => []};
    },
    location: {origin: "http://localhost"}, URL,
  });
  const items = ["twitter", "mastodon", "tumblr"].map(platform => ({
    platform, source: "bluesky", source_id: "1", text: "Post", raw: {},
  }));
  page.setItems(items);
  page.render();
  assert.equal(elements.results.children[0].children.length, 3);
  checkboxes.find(input => input.value === "mastodon").checked = false;
  elements.platforms.events.change();
  assert.equal(elements.results.children[0].children.length, 2);
  elements.group.checked = true;
  elements.group.events.change();
  assert.equal(elements.results.children[0].children[1].children.length, 2);
  checkboxes.forEach(input => { input.checked = ["twitter", "tumblr"].includes(input.value); });
  page.previewUrl();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests[0], {
    url: "/api/preview-url",
    body: {url: elements.url.value, platforms: ["twitter", "tumblr"]},
  });
  checkboxes.forEach(input => { input.checked = false; });
  page.previewUrl();
  assert.equal(requests.length, 1);
  assert.match(elements.status.textContent, /Select at least one platform/);
  elements.replay.events.click();
  assert.equal(requests.length, 1);
});
