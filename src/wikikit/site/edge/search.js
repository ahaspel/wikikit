// CloudFront Function (viewer-request, cloudfront-js-2.0) on /search-api/*.
// An ALLOW-LIST: the one call the site makes, to this book's own index, and the
// health probe.  Nothing else reaches the search server, whatever key it holds.
// Not behind the pages' password: the page sends its search key in the same
// header, and only the pages, which are behind it, carry that key.
function handler(event) {
  var request = event.request;
  var uri = request.uri.replace(/^\/search-api/, '');
  var method = request.method;
  if ((uri === '/indexes/__INDEX__/search' && (method === 'POST' || method === 'OPTIONS')) ||
      (uri === '/health' && (method === 'GET' || method === 'HEAD'))) {
    request.uri = uri;
    return request;
  }
  return { statusCode: 403, statusDescription: 'Forbidden',
           headers: { 'cache-control': { value: 'no-store' } } };
}
