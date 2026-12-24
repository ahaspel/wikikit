// CloudFront Function (viewer-request, cloudfront-js-2.0) on a book's pages.
// Filled and deployed by wikikit.site.hosting, which tests it first.
//
// GATE: "" = the site is open.  Otherwise the sha256 of the one Authorization
// header let in; "unset" matches nothing, so a new site is shut to everyone
// until a password is set.  The hash lives only in the deployed function.
var crypto = require('crypto');
var GATE = '__GATE__';

function queryString(qs) {
  var parts = [];
  for (var k in qs) {
    var all = qs[k].multiValue || [qs[k]];
    for (var i = 0; i < all.length; i++) parts.push(all[i].value === '' ? k : k + '=' + all[i].value);
  }
  return parts.length ? '?' + parts.join('&') : '';
}

function refuse(code, text, headers) {
  headers['cache-control'] = { value: 'no-store' };
  return { statusCode: code, statusDescription: text, headers: headers };
}

function handler(event) {
  var request = event.request;
  var headers = request.headers;
  var host = headers.host ? headers.host.value : '';
  if (host.indexOf('www.') === 0) {
    return { statusCode: 301, statusDescription: 'Moved Permanently', headers: {
      location: { value: 'https://' + host.slice(4) + request.uri + queryString(request.querystring) } } };
  }
  // The scraper that says Chrome on Windows and sends no sec-ch-ua, which every
  // real Chromium has sent over HTTPS since v89 (britannica11.org, Oct 2026).
  var ua = headers['user-agent'] ? headers['user-agent'].value : '';
  if (ua.indexOf('Windows NT') !== -1 && ua.indexOf('Chrome/') !== -1 && !headers['sec-ch-ua']) {
    return refuse(403, 'Forbidden', {});
  }
  if (GATE) {
    var sent = headers.authorization ? headers.authorization.value : '';
    if (crypto.createHash('sha256').update(sent).digest('hex') !== GATE) {
      return refuse(401, 'Unauthorized', { 'www-authenticate': { value: 'Basic realm="Preview"' } });
    }
  }
  // One page shows every article; the page reads the id from its address.
  if (request.uri.indexOf('/article/') === 0) request.uri = '/viewer.html';
  return request;
}
