// AJ#: Preserve saved Markup Comparison links from the original Trace PDF home page.
if (new URLSearchParams(location.search).has("job")) {
  location.replace("/markup.html" + location.search + location.hash);
}
