# The bot on a cloud server

On a small rented server the bot runs day and night, whatever happens to your home computer, its power or its internet.
Everything below can be done from a phone. Your home bot keeps working until step 5.

## 1. Rent the server

Any provider with Ubuntu works (Vultr, DigitalOcean, AWS Lightsail, ...). Choose:

- **Ubuntu 24.04**, the smallest shared-CPU plan with **1 GB of memory** (about $5 to $6 a month), a location near you
- billing by the hour, if offered: if step 2 says WEEX does not answer that server, delete it and you have paid for an hour

## 2. Install the bot

Open the server's **console** in the provider's website (sign in as root with the password it shows), paste this line and press Enter:

```
curl -fsSL https://raw.githubusercontent.com/Poker-Manager-APP/WeexBot/main/cloud/install.sh | sudo bash
```

It first checks that WEEX answers this server. Then it installs the bot and asks for two things:

- **an app password** for the app on this server
- **your Cloudflare tunnel's install command** (step 3). Press Enter to skip it; run the same line again when you have it

At the end it prints **this server's address**. You need it in step 4.

## 3. Give it a web address

In Cloudflare, Zero Trust:

1. **First the lock:** Access > Applications > your bot's application > add the new address (for example `cloud.yourdomain.com`), so the same sign-in as today guards it.
2. Networks > Tunnels > **Create a tunnel** > Cloudflared > any name. Copy the install command it shows and paste it into the installer.
3. Public hostname: `cloud.yourdomain.com`, service **HTTP**, `localhost:8787`.

Use a new tunnel, not the one of your home computer: one tunnel on two computers sends you to either of them at random.

## 4. Let the server use your WEEX key

In WEEX, API management: add the server's address to the key's allow-list. Keep the key without withdrawal permission.
On a server the keys are protected by file permissions only (Windows encrypts them), so the allow-list is what makes a copied key useless.

## 5. Move the bot

1. Home bot: Settings > **Move to a cloud server** > Download the move file. This turns the home bot **off**, and it stays off.
2. Server bot (at its new address): Settings > **Move in from another computer** > Load a move file.
3. Settings > API keys: enter the three WEEX keys there.
4. Check that your balance, positions and strategies are right. Then **Turn the bot on**.

Strategies, settings, open trades with their DCA and TP orders, history, alerts and the scorecard come along.

**Never turn both on.** Two bots on one account would each place their own orders. When the server has run well for a few days,
close the program at home and turn its "start when Windows starts" off.

To go back home, do the same in the other direction.

## Good to know

- Updates: the same button in the app (Settings > Program version). The server checks the new version, tries it out, and only then switches.
- If the program stops for any reason, the server starts it again within seconds; after a restart of the server it starts by itself.
- Nothing on the server is open to the internet except what your provider opens for its own console (SSH). The app is reachable through the tunnel only.
- To look at its log on the server: `journalctl -u weexbot -n 50`
- Times (the daily report) are in Eastern time. For another zone, put `WEEXBOT_TZ=America/Chicago` right before `bash` in the install line.
