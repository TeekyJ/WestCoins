#!/usr/bin/env bash
# macOS / Linux build. Downloads a private copy of Java 25 and Gradle into .tools.
set -e
cd "$(dirname "$0")"
mkdir -p .tools
os=linux; [ "$(uname)" = Darwin ] && os=mac
arch=x64; case "$(uname -m)" in arm64|aarch64) arch=aarch64;; esac
if [ ! -f .tools/jdk.ok ]; then
  echo "Downloading Java 25..."
  curl -fL "https://api.adoptium.net/v3/binary/latest/25/ga/$os/$arch/jdk/hotspot/normal/eclipse" -o .tools/jdk.tgz
  mkdir -p .tools/jdk && tar xzf .tools/jdk.tgz -C .tools/jdk && rm .tools/jdk.tgz && touch .tools/jdk.ok
fi
if [ ! -f .tools/gradle.ok ]; then
  echo "Downloading Gradle..."
  curl -fL https://services.gradle.org/distributions/gradle-9.6.1-bin.zip -o .tools/gradle.zip
  unzip -qo .tools/gradle.zip -d .tools && rm .tools/gradle.zip && touch .tools/gradle.ok
fi
JAVA_HOME="$(echo "$PWD"/.tools/jdk/*)"
[ -d "$JAVA_HOME/Contents/Home" ] && JAVA_HOME="$JAVA_HOME/Contents/Home"
export JAVA_HOME
.tools/gradle-9.6.1/bin/gradle build --no-daemon
echo "Done! Your mod: $PWD/build/libs/westcoins-0.1.0.jar"
