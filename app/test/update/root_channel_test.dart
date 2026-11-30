import 'dart:convert';

import 'package:dsh_app/update/checker.dart';
import 'package:dsh_app/update/release.dart';
import 'package:dsh_app/update/update_config.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support.dart';

Map<String, Object?> rootRelease(String version, {bool draft = false, String? repo, bool digest = true}) {
  final tag = 'v$version';
  final name = 'dsh-go-${version.split('+').first}-arm64.apk';
  final base = 'https://github.com/${repo ?? rootUpdateRepo}/releases/download/$tag';
  return {
    'draft': draft,
    'prerelease': true,
    'tag_name': tag,
    'html_url': 'https://github.com/${repo ?? rootUpdateRepo}/releases/tag/$tag',
    'assets': [
      {'name': name, 'browser_download_url': '$base/$name', 'size': 64, if (digest) 'digest': 'sha256:${'a' * 64}'},
      {'name': checksumsName, 'browser_download_url': '$base/$checksumsName', 'size': 100},
    ],
  };
}

void main() {
  test('Root mode ignores mirror/feed/beta settings and uses only own list API', () {
    final sources = buildUpdateSources(
      rootChannel: true,
      mirror: 'https://dl.dshtui.com',
      feed: 'https://go.dshtui.com/beta/update.json',
      accelerators: 'https://mirror.example/',
      channelToken: 'SYNTHETIC_DO_NOT_SEND',
    );
    expect(sources.rootChannel, isTrue);
    expect(sources.channel, isNull);
    expect(sources.feed, isNull);
    expect(sources.mirrors, [UpdateMirror.github]);
    final endpoint = sources.metadataEndpoints(preferred: 'manifest:dshgo').single;
    expect(endpoint.url.toString(), 'https://api.github.com/repos/FlyCatdev/dsh-Go-root/releases?per_page=100');
    expect(endpoint.headers, isEmpty);
    expect(endpoint.kind, EndpointKind.githubApi);
  });

  test('Root downloads refuse cached upstream/CDN/beta URLs and never add tokens', () {
    final own = Uri.parse('https://github.com/$rootUpdateRepo/releases/download/v1.4.2-root.3/a.apk');
    final sources = UpdateSources(
      rootChannel: true,
      channel: UpdateChannel.tryCreate(token: 'SYNTHETIC_DO_NOT_SEND'),
      mirrors: [UpdateMirror.selfHosted(), ...publicMirrors],
    );
    final urls = sources.downloadUrls([
      Uri.parse('https://github.com/ccch1mneyyy/dsh-go/releases/download/v9.0.0/a.apk'),
      Uri.parse('https://dl.dshtui.com/download/9.0.0/a.apk'),
      Uri.parse('https://go.dshtui.com/beta/9.0.0/a.apk'),
      own,
      own,
    ]);
    expect(urls, hasLength(1));
    expect(urls.single.url, own);
    expect(urls.single.headers, isEmpty);
    expect(isOwnRootReleaseUrl(Uri.parse('http://github.com/$rootUpdateRepo/releases/download/v1/a.apk')), isFalse);
    expect(
      isOwnRootReleaseUrl(Uri.parse('https://user@github.com/$rootUpdateRepo/releases/download/v1/a.apk')),
      isFalse,
    );
  });

  test('legacy sources still use stable latest endpoint and established defaults', () {
    final sources = buildUpdateSources(rootChannel: false, mirror: '', feed: '', accelerators: '');
    expect(sources.rootChannel, isFalse);
    expect(sources.metadataEndpoints().map((e) => e.url.toString()), [
      'https://github.com/ccch1mneyyy/dsh-go/releases/latest/download/update.json',
      'https://api.github.com/repos/ccch1mneyyy/dsh-go/releases/latest',
    ]);
  });

  test('selects highest Root numeric version, not API order or stable/draft entries', () {
    final chosen = parseRootGithubReleases([
      rootRelease('1.4.2-root.2'),
      rootRelease('9.0.0'),
      rootRelease('9.0.0-root.1', draft: true),
      null,
      {'tag_name': 42},
      rootRelease('1.4.2-root.10'),
      rootRelease('1.4.2-root.3'),
    ]);
    expect(chosen.version.name, '1.4.2-root.10');
    expect(chosen.apkFor(ApkFlavor.arm64)!.sha256, 'a' * 64);
  });

  test('numeric build comparison is retained when release tags provide both builds', () {
    expect(
      parseRootGithubReleases([rootRelease('1.4.2-root.3+100'), rootRelease('1.4.2-root.3+101')]).version.build,
      101,
    );
  });

  test('ignores releases with wrong repo/name, absent or invalid asset and no hash route', () {
    final noAssets = rootRelease('9.0.0-root.1')..['assets'] = [];
    final badAssets = rootRelease('9.0.0-root.2')..['assets'] = 'invalid';
    final wrongName = rootRelease('9.0.0-root.3');
    (wrongName['assets'] as List).first['name'] = 'dsh-go-other-arm64.apk';
    final noSize = rootRelease('9.0.0-root.4');
    (noSize['assets'] as List).first['size'] = 0;
    final noHash = rootRelease('9.0.0-root.5', digest: false);
    (noHash['assets'] as List).removeLast();
    final chosen = parseRootGithubReleases([
      noAssets,
      badAssets,
      wrongName,
      noSize,
      noHash,
      rootRelease('9.0.0-root.6', repo: 'ccch1mneyyy/dsh-go'),
      rootRelease('1.4.2-root.3'),
    ]);
    expect(chosen.version.name, '1.4.2-root.3');
    expect(() => parseRootGithubReleases([noAssets, noHash]), throwsFormatException);
    expect(() => parseRootGithubReleases({'tag_name': 'v1.4.2-root.3'}), throwsFormatException);
  });

  test('keeps the own SHA256SUMS fallback when API digest is absent', () {
    final chosen = parseRootGithubReleases([rootRelease('1.4.2-root.3', digest: false)]);
    expect(chosen.apkFor(ApkFlavor.arm64)!.sha256, isNull);
    expect(chosen.checksumsUrl.toString(), endsWith('/v1.4.2-root.3/SHA256SUMS'));
  });

  test('checker discovers Root prereleases with no latest endpoint or upstream fallback', () async {
    final url = rootGithubReleasesApi.toString();
    final http = FakeHttp({
      url: (_, _) => textResponse(jsonEncode([rootRelease('1.4.2-root.3')])),
    });
    final result = await UpdateChecker(
      http: http,
      sources: buildUpdateSources(rootChannel: true, channelToken: 'SYNTHETIC_DO_NOT_SEND'),
      userAgent: 'beta agent must not be used',
    ).check();
    expect((result as CheckFound).release.version.name, '1.4.2-root.3');
    expect(http.urls, [url]);
    expect(http.requests.single.$2['authorization'], isNull);
    expect(http.requests.single.$2['user-agent'], isNull);
    expect(http.requests.single.$2['accept'], 'application/vnd.github+json');
  });

  test('Root API failure does not contact original feed, latest asset or accelerator', () async {
    final http = FakeHttp();
    expect(await UpdateChecker(http: http, sources: buildUpdateSources(rootChannel: true)).check(), isA<CheckFailed>());
    expect(http.urls, [rootGithubReleasesApi.toString()]);
  });
}
