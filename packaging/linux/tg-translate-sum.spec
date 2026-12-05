Name:           tg-translate-sum
Version:        0.2.6
Release:        1%{?dist}
Summary:        Chat translator and summarizer for Telegram

License:        GPL-3.0-or-later
URL:            https://codeberg.org/gerstavros/tg-chat-translate-sum
BuildArch:      x86_64

Source0:        tg-translate-sum
Source1:        tg-translate-sum.desktop
Source2:        tg-translate-sum.png
Source3:        LICENSE

Requires:       xdg-utils
Recommends:     vlc

%description
Translate and summarize Telegram chats, channels and groups using
OpenAI-compatible providers. Video playback uses the installed VLC
when available, otherwise the system default player.

%prep

%build

%install
install -Dm755 %{SOURCE0} %{buildroot}%{_bindir}/tg-translate-sum
install -Dm644 %{SOURCE1} %{buildroot}%{_datadir}/applications/tg-translate-sum.desktop
install -Dm644 %{SOURCE2} %{buildroot}%{_datadir}/pixmaps/tg-translate-sum.png
install -Dm644 %{SOURCE3} %{buildroot}%{_datadir}/licenses/tg-translate-sum/LICENSE

%files
%{_bindir}/tg-translate-sum
%{_datadir}/applications/tg-translate-sum.desktop
%{_datadir}/pixmaps/tg-translate-sum.png
%{_datadir}/licenses/tg-translate-sum/LICENSE

%changelog
* Sat Dec 05 2026 gerstavros <contact@gerstavros.com> - 0.2.6-1
- OpenRouter and OpenCode providers, bug fixes, speed optimizations.
