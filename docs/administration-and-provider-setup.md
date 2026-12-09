# AI Technical Content Studio administration and provider setup

Use this guide to find the credentials on each provider’s website, enter them in Studio, and verify the connection. Start with [LinkedIn](#linkedin), or jump to [other publishing platforms](#other-publishing-platforms), [Studio sign-in](#studio-sign-in), [Administration fields](#administration-fields), or [feature flags](#feature-flags).

## Before you start

1. Open the Studio frontend. In local development, it runs at `http://127.0.0.1:3001`. Open **Administration → Authentication & Providers** as an Admin.
2. Choose **Sign-in providers** to let users log in to Studio, or **Publishing providers** to let users connect an external publishing account. Select **Configure** on the provider’s row.
3. For OAuth, copy the **full callback URL** displayed under **Redirect URL**. Register it in the provider’s developer console. The scheme, hostname, port, and path must match. The callback is on the Studio frontend. When the provider requires HTTPS, use your Studio deployment’s HTTPS URL. Keep using that same frontend origin through the consent flow.
4. Enter developer-app credentials under **Administration**, and individual API keys or application passwords under **Publishing Hub → Connected platforms → Connect account**. Enter secrets directly in Studio’s password fields.

| Purpose | Callback path on the Studio frontend |
| --- | --- |
| Studio sign-in | `/api/studio/auth/<provider-slug>/callback` |
| Publishing account connection | `/api/studio/connections/<provider-slug>/callback` |

## LinkedIn

### Find the details on LinkedIn

1. Sign in to [LinkedIn Developer Apps](https://www.linkedin.com/developers/apps) and open **My apps**. Select the app that issued the Client ID you already have. If starting from scratch, choose **Create app** and complete the app details. If LinkedIn asks for a LinkedIn Page, select the appropriate Page.
2. Open the app’s **Auth** tab. Under **Application credentials**, copy the **Client ID** and **Primary Client Secret** (or **Client Secret** if LinkedIn shows only one). Use the primary value in Studio. LinkedIn retains the secondary value during secret rotation. [LinkedIn credential and secret rotation guide](https://learn.microsoft.com/en-us/linkedin/shared/api-guide/best-practices/secure-applications)
3. Still under **Auth**, find **Authorized redirect URLs for your app**. Add the full HTTPS callback that Studio shows for LinkedIn. It ends with `/api/studio/connections/linkedin/callback`. The URL comes from Studio and is registered on LinkedIn. [LinkedIn callback setup](https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow)
4. Open the app’s **Products** tab. Check for **Sign In with LinkedIn using OpenID Connect** and **Share on LinkedIn**. Request access to any missing product from this tab. Return to **Auth** and verify that the scopes `openid`, `profile`, and `w_member_social` are available. These scopes cover identifying the member and publishing on their behalf. [LinkedIn sign-in product](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2) · [Share on LinkedIn](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin)
5. If LinkedIn asks you to verify the app’s association with a Page, use **Settings → Verify → Generate URL** in the developer app. The Page’s super admin uses that URL to approve the association. App-to-Page verification appears in **Settings**, while product access is checked in **Products** and reflected in the scopes under **Auth**. If nothing shows as pending, check whether both products and all three scopes are already available. [LinkedIn Page verification](https://www.linkedin.com/help/linkedin/answer/a1665329) · [LinkedIn product review states](https://www.linkedin.com/help/lms/answer/a1449586/)

If Studio displays an `http://127.0.0.1:3001` callback, set `STUDIO_PUBLISHING_ORIGIN` to your Studio frontend’s actual HTTPS origin in the backend configuration. Open Studio at that origin and copy the newly displayed callback into LinkedIn. Studio validates the callback against the configured origin.

### Enter the details in Studio

Open **Administration → Authentication & Providers → Publishing providers → LinkedIn → Configure**.

| Studio field | Value and source |
| --- | --- |
| **Provider name** | Keep **LinkedIn** or use a display name your team recognizes. |
| **Enabled** | On. |
| **Client ID** | LinkedIn app → **Auth** → **Client ID**. |
| **Client secret** | LinkedIn app → **Auth** → **Primary Client Secret**. |
| **Redirect URL** | Studio’s displayed callback, registered in LinkedIn **Auth**. Leave the Studio field empty to use its displayed default. |
| **Scopes** | `openid profile`. |
| **Publishing scopes** | `w_member_social`. |
| **Allow publishing** | On for direct publishing. |
| **Authorization endpoint** | Keep `https://www.linkedin.com/oauth/v2/authorization`. |
| **Token endpoint** | Keep `https://www.linkedin.com/oauth/v2/accessToken`. |
| **User info endpoint** | Keep `https://api.linkedin.com/v2/userinfo`. |
| **API version** | Use a supported `YYYYMM` version. The LinkedIn versioning page listed `202611` when checked on 5 December 2026. [LinkedIn API versioning](https://learn.microsoft.com/en-us/linkedin/marketing/versioning) |
| **Analytics scopes / Allow analytics** | Leave scopes blank. Studio’s LinkedIn adapter supports personal posting and has no automatic metrics collection. |

Select **Save provider**. Open **Publishing Hub → Connected platforms → LinkedIn → Connect account → Continue to LinkedIn**. Sign in as the member whose personal profile will publish and approve the request. Verify that **Connected** appears in Studio. For a first check, prepare a post and select **Save publication draft**.

If you see **LinkedIn: Status error**, inspect the connection result in the Publishing Hub and check whether the Studio frontend can reach the backend. A callback error points to the registered URI, whereas a permission error calls for checking the app’s products, available scopes, and member consent.

## Other publishing platforms

For providers that use OAuth, get the app credentials from the provider portal, save them under **Administration → Publishing providers → Configure**, and complete consent from **Publishing Hub → Connected platforms**. For credentials issued to an individual user or site, enable the provider in Administration and enter those credentials when connecting the account in the Hub.

### WordPress.com

1. Sign in to the [WordPress.com developer app manager](https://developer.wordpress.com/apps/). Open the existing application or create one, register Studio’s `wordpress` callback, and copy the app’s **Client ID** and **Client Secret** from its details.
2. In Studio’s **WordPress** provider, save those values. Keep the prefilled OAuth endpoints and publishing scopes `posts media`. Turn on **Enabled** and **Allow publishing**.
3. In the Hub, choose **OAuth authorization**. For **WordPress.com site hostname or ID**, copy the hostname from the site URL, such as `myblog.wordpress.com`, or enter the numeric site ID if you already have it. Authorize with a WordPress.com account that can publish to that site. [WordPress.com OAuth and site selection](https://developer.wordpress.com/docs/api/oauth2/)

### Self-hosted WordPress

1. Sign in to your site’s WordPress admin as the user who will publish. Open **Users → Profile → Application Passwords**, give the integration a name, and select **Add New Application Password**. Copy the generated password when it appears.
2. In Studio’s **WordPress** provider, add the site hostname to **Approved site hostnames**. Use only the hostname in this field. Enable the provider and save.
3. In the Hub choose **Self-hosted application password** if both connection methods are displayed. Enter **Site HTTPS URL**, **Username**, and the generated **Application password**, then choose **Verify and connect**. [WordPress application password authentication](https://developer.wordpress.org/rest-api/using-the-rest-api/authentication/)

### Medium

1. If you already manage a legacy Medium OAuth application, locate its existing **Client ID** and **Client Secret** in the app records. Where you can edit its callback, register Studio’s `medium` callback. In Studio keep `basicProfile` and publishing scope `publishPost`.
2. If you already have a valid Medium integration token, select **Existing integration token** in the Hub if both methods are offered, enter the token, and verify it. Medium’s archived documentation describes the legacy token location under account **Settings → Integration tokens**. Medium stopped offering new integration tokens. If you have neither legacy credential, export the article and paste or import it in Medium’s editor. [Medium’s archived integration documentation](https://github.com/Medium/medium-api-docs)

### Dev.to

1. Sign in to DEV and open **Settings → Extensions**. Find **DEV Community API Keys**, name the integration, generate a key, and copy it. [DEV Extensions](https://dev.to/settings/extensions)
2. Enable **Dev.to** and **Allow publishing** in Studio. Under **Connected platforms → Dev.to**, paste the **API key** and select **Verify and connect**. [Forem API authentication](https://developers.forem.com/api/v1)

### Hashnode

1. Sign in to Hashnode and open account **Settings → Developer**. Under **Personal Access Tokens**, choose **Generate new token** and copy it.
2. Open your blog’s dashboard and copy the **publication ID** from its URL. Hashnode also documents a CLI lookup using the publication hostname. Confirm that your user can publish to that blog and that the publication has Pro access for the GraphQL API. [Find the token and publication ID](https://hashnode.com/blog/publishing-a-blog-post-to-hashnode-using-a-custom-editing-interface) · [Hashnode CLI lookup](https://hashnode.com/blog/hashnode-cli) · [Hashnode API plan requirements](https://hashnode.com/changelog/2026-05-13-graphql-api-paid-access)
3. Enable **Hashnode** and **Allow publishing** in Studio. In the Hub, enter **Personal access token** and **Publication ID**, then select **Verify and connect**.

### Ghost

1. Open the publication’s Ghost Admin site. Under **Settings → Advanced → Integrations**, select **Add custom integration** and give it a name.
2. Open the new integration and copy its **Admin API key**. Use the Ghost admin domain shown for the integration. Ghost(Pro) sites can have a separate admin domain from the public blog.
3. In Administration, add the admin hostname to **Approved site hostnames** and enable Ghost publishing. In the Hub, enter **Admin HTTPS URL** and **Admin API key**, then select **Verify and connect**. [Ghost custom integrations](https://ghost.org/integrations/custom-integrations/) · [Ghost Admin API and admin domain](https://ghost.org/docs/admin-api/)

### Substack

Substack is **export-only** in Studio. No credentials or callback are needed. Export the article, open your Substack publication dashboard, and create a post. Paste or import the content, review the media and audience, then publish in Substack. [Substack publishing instructions](https://support.substack.com/hc/en-us/articles/29152946791188-How-can-I-publish-on-Substack)

### X

1. Open the [X developer console](https://console.x.com/) and select or create the app with API write access. In the app’s **User authentication settings**, enable OAuth 2.0 user authentication, choose a web app, enable read and write access, and register Studio’s `x` callback.
2. Copy the **OAuth 2.0 Client ID** and **Client Secret** shown for user authentication. Use these credentials in Studio’s X provider. Keep base scopes `tweet.read users.read offline.access` and publishing scope `tweet.write`. Enable and save the provider.
3. Connect X from the Hub and approve consent using the account that will publish. If you change scopes, reauthorize that account. [X developer console documentation](https://docs.x.com/fundamentals/developer-portal) · [X OAuth scopes and PKCE](https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code)

### Facebook Pages

1. Open [Meta for Developers → My Apps](https://developers.facebook.com/apps/) and select or create the app for your Facebook Login and Pages use case. Go to **App settings → Basic** and copy **App ID** and **App secret**. Under the login settings for your app, add the Studio `facebook` callback to **Valid OAuth Redirect URIs**.
2. In Studio, enter those credentials and a supported Graph API version in `vNN.0` format. Keep the base scopes `pages_show_list,pages_read_engagement` and publishing scope `pages_manage_posts`. Verify any app review or access requirements for your intended users. [Meta Pages API setup](https://developers.facebook.com/docs/pages-api/getting-started/) · [Meta Graph API versions](https://developers.facebook.com/docs/graph-api/changelog/)
3. Find the destination’s numeric **Page ID** in Facebook. Open the Page’s **About → Page transparency** and look for **Page ID**. If the Page interface doesn’t show it, use Meta’s Graph API Explorer page-listing procedure to identify the Page by name and copy its `id`. Enter the Page ID in the Hub and continue to Meta as a user authorized to publish on that Page. [Meta page-listing procedure](https://developers.facebook.com/docs/insights/get-started/)

### Threads

1. In [Meta for Developers → My Apps](https://developers.facebook.com/apps/), select or create an app with the Threads use case. Open **App settings → Basic** and copy the **Threads App ID** and **Threads App Secret**.
2. In the Threads use case’s authorization settings, register Studio’s `threads` callback. Enter the Threads credentials in Studio. Keep base scope `threads_basic`, publishing scope `threads_content_publish`, and analytics scope `threads_manage_insights` if you have insights access and enable **Allow analytics**.
3. Enable and save the provider, then connect the Threads profile in the Hub and consent to the requested access. [Meta’s Threads API authorization and credential documentation](https://www.postman.com/meta/threads/documentation/dht3nzz/threads-api)

### Bluesky

1. Sign in at [Bluesky](https://bsky.app/). Copy the **handle** from your profile. In **Settings**, find **App Passwords** and create a dedicated password for Studio.
2. Enable Bluesky in Studio. In the Hub, enter **Bluesky handle** and **App password**, then choose **Verify and connect**. This connector uses the hosted `bsky.social` service. [Bluesky app password instructions](https://bsky.social/about/blog/5-19-2023-user-faq)

## Studio sign-in

Choose **Administration → Authentication & Providers → Sign-in providers**. Copy each provider’s displayed callback before registering the app. For the built-in providers, keep the prefilled endpoints unless your provider specifies an approved change. Enable and save the provider, then test a sign-in.

### Microsoft Entra ID

1. Sign in to the [Microsoft Entra admin center](https://entra.microsoft.com/). In the intended directory, go to **Entra ID → App registrations → New registration**. On **Authentication**, add a **Web** redirect URI using Studio’s `entra` callback. The Studio connector uses the configured tenant.
2. From the registration’s **Overview**, copy **Application (client) ID** and **Directory (tenant) ID**. In **Certificates & secrets → Client secrets**, create a client secret and copy its **Value** while it is visible. The **Secret ID** identifies the record.
3. In Studio, map those three values to **Client ID**, **Entra tenant ID**, and **Client secret**. Keep `openid profile`, subject claim `oid`, and the prefilled `{tenant}` endpoint templates. [Microsoft app registration](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app) · [Microsoft client secret setup](https://learn.microsoft.com/en-us/entra/identity-platform/howto-create-service-principal-portal#option-3-create-a-new-client-secret)

### Google

1. In the [Google Cloud console](https://console.cloud.google.com/auth/clients), select the project. Under **Google Auth Platform**, complete **Branding** and **Audience**. For an external app in testing, add the Google accounts allowed to test it in **Audience**.
2. Open **Clients → Create client**, choose **Web application**, and add the Studio `google` callback under **Authorized redirect URIs**. Create or open the client and copy its **Client ID** and **client secret**. Save the secret when Google displays or downloads it.
3. In Studio, enter the credentials and keep `openid profile`, subject claim `sub`, and the prefilled Google endpoints, **Issuer**, and **JWKS endpoint**. [Google web-server OAuth setup](https://developers.google.com/identity/protocols/oauth2/web-server) · [Google OIDC metadata and claims](https://developers.google.com/identity/openid-connect/openid-connect)

### GitHub

1. In GitHub go to **Settings → Developer settings → OAuth Apps → New OAuth App**. For an organization-owned app, start from the organization’s settings. Enter the Studio homepage and the exact `github` callback in **Authorization callback URL**.
2. In the app’s details, copy **Client ID** and select **Generate a new client secret**. Copy the resulting value when shown.
3. In Studio, enter both credentials. Keep `read:user`, subject claim `id`, and **User info endpoint** `https://api.github.com/user`. [GitHub OAuth app registration](https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app)

### Custom OAuth2 and OIDC

1. Choose **Add OAuth2** or **Add OIDC** in Studio. Enter a **Provider name** and a stable **Provider slug**. Use up to 16 characters, starting with a lowercase letter and using lowercase letters, digits, or hyphens.
2. In your identity provider’s admin console, create a confidential web client and register Studio’s displayed callback. Copy the **Client ID** and **Client secret**.
3. Find the provider’s official OAuth documentation or OpenID Connect discovery URL. For OIDC, copy the exact `issuer`, `authorization_endpoint`, `token_endpoint`, and `jwks_uri` into the matching Studio fields. Include `openid` in **Scopes**. Studio supports RS256 ID tokens. Use `sub` unless the provider documents a different immutable subject claim.
4. For OAuth2, enter the documented authorization and token endpoints and the **User info endpoint**. Set **Stable subject claim** to the immutable user ID field supplied by that endpoint, for example `id` if documented by the provider. Use public HTTPS endpoints. Save and test the login. Keep the slug and subject mapping stable for existing users. Custom registrations are for Studio sign-in.

### First Admin and user roles

In local development, leave **Require sign-in** off while configuring your first provider. Sign in once through **Settings → Sign in with SSO**, then sign out to return to the local workspace. In **Settings → User roles**, set the new SSO user’s role to **Admin**. Sign in again and confirm Administration opens before enabling **Require sign-in**. A new SSO user starts as Reader and has a separate workspace from local-mode content.

| Role | Permissions |
| --- | --- |
| **Reader** | Read articles, assets, publication history, and analytics. |
| **Author** | Also generate articles and create publication drafts. |
| **Editor** | Also approve articles or request editorial changes. |
| **Publisher** | Also connect accounts, schedule and publish posts, and update analytics. |
| **Admin** | Also administer providers, feature flags, and user roles. |

For a fresh production deployment, bootstrap an SSO provider using the backend environment settings in the [repository README](../README.md#single-sign-on-and-roles). Sign in, copy **Workspace ID** from **Settings → Your account**, and run this in the Studio backend environment using that ID.

```powershell
python -m studio_auth --user-id WORKSPACE_ID --role Admin
```

Sign back in as the first Admin. Set `STUDIO_SSO_ORIGIN` to the external HTTPS frontend origin and use `STUDIO_PUBLISHING_ORIGIN` if publishing uses another origin. Set the same internal `STUDIO_API_KEY` on the frontend and backend. Keep the Fernet `STUDIO_PROVIDER_KEY` or its `STUDIO_PUBLISHING_KEY` fallback in the server secret store and give API and worker processes consistent keys.

## Administration fields

| Field | How to use it |
| --- | --- |
| **Provider name** | Visible label in Studio. |
| **Provider slug** | Stable ID for a new custom sign-in provider. It becomes part of its callback path. |
| **Enabled** | Makes a provider available when the required settings are present. |
| **Client ID / Client secret** | Copy both from the same OAuth app registration. The saved secret is write-only. Leave it blank when editing other fields, or enter a new value to rotate it. |
| **Clear stored client secret** | Removes the secret. Disable a provider that requires a secret before clearing it. |
| **Redirect URL** | Register the exact displayed frontend callback. Leave this field empty to use the default. |
| **Scopes** | Base permissions Studio asks the user to grant. Keep the built-in values unless the provider requires a change. |
| **Authorization endpoint / Token endpoint** | Provider URLs for user consent and for exchanging or refreshing tokens. |
| **User info endpoint** | Provider URL for retrieving the signed-in identity when the flow uses it. Keep an optional prefilled blank field empty. |
| **Issuer / JWKS endpoint** | Exact OIDC identity issuer and public signing-key URL, usually from the provider’s discovery metadata. |
| **Stable subject claim** | Immutable user ID field. Changing it after login can associate the user with a different workspace. |
| **Entra tenant ID** | **Directory (tenant) ID** from the Entra app registration. |
| **API version** | Supported `YYYYMM` value for LinkedIn or `vNN.0` for Meta Graph API. |
| **Publishing scopes / Analytics scopes** | Extra permissions requested during consent when the corresponding provider policy is enabled. |
| **Allow publishing / Allow analytics** | Permits that feature for the provider where Studio’s adapter supports it. Provider permissions and global flags still apply. |
| **Approved site hostnames** | Comma-separated hostname allowlist for self-hosted WordPress or Ghost, such as `blog.example.org`. Enter hostnames without URL schemes or paths. |
| **Save provider / Close** | Save applies the new settings to future requests. Close exits the form. |

## Feature flags

In **Administration → Feature flags**, select the desired options and click **Save feature flags**.

| Flag | Effect |
| --- | --- |
| **Require sign-in** | Requires an SSO session. Test sign-in and promote the first SSO Admin before enabling it locally. Production requires SSO from startup. |
| **Allow new account connections** | Allows connecting or reauthorizing accounts. Users can still disconnect existing accounts when this flag is off. |
| **Allow direct publishing** | Allows Studio to deliver posts, including worker delivery. |
| **Allow scheduling** | Allows new schedules and delivery of due scheduled posts. Turning it off pauses scheduled delivery. |
| **Allow analytics updates** | Allows metrics updates. Users with access can still read stored metrics when updates are off. |
| **Enable World Class Content Mode** | Applies World Class Mode to new articles. Delivery requires a passing quality check, a rendered diagram, and editor approval. |

## Verify the connection and publish

1. As a **Publisher** or **Admin**, open **Publishing Hub → Connected platforms → Connect account**. For OAuth, choose **Continue to [platform]** and approve consent. For manual credentials, choose **Verify and connect**. Check the account name and **Connected** status.
2. Open a completed article and choose **Publishing Hub → Prepare**. Review the destination, account, copy, links, and images. Choose **Save publication draft**, **Schedule publication**, or **Publish now**. Use **Repurpose for multiple platforms** to create editable drafts for several destinations.
3. Use **Publishing queue**, **Scheduled posts**, and **Publishing history** to follow delivery. For items under **Failed posts**, inspect the error and check the destination before retrying an uncertain send.
4. Review **Analytics**. Automatic metrics are available where supported for Dev.to, X, Facebook Pages, Threads, and Bluesky. Available measures depend on platform, consent, and adapter. Use manual metrics where offered.

| Symptom | What to check |
| --- | --- |
| Administration is missing | The signed-in user needs **Admin**. Check the [first Admin steps](#first-admin-and-user-roles). |
| OAuth redirect mismatch or invalid state | Compare the displayed, stored, and registered callbacks. Restart the connection from the same frontend origin. `localhost` and `127.0.0.1` are different hosts. |
| Invalid client or secret | Check the app ID, active secret, and expiration in the provider console. Save a replacement in Studio if needed. |
| Missing permission | Check the app’s product access and scopes, the user’s platform permissions, and Studio policies. Reauthorize after changing scopes. |
| Connect button is missing | Check the Studio role, provider’s enabled state and credential readiness, and **Allow new account connections**. |
| Token expired or access was revoked | Use **Reauthorize** with the same destination account. For a manual credential, replace it when prompted. |
| Wrong or retired API version | Check the provider’s version documentation and update **API version**. If a send was uncertain, check the destination before retrying. |
| Images fail to load on the destination | Configure `STUDIO_PUBLIC_MEDIA_BASE_URL` with a reachable HTTPS media origin for externally fetched assets. Test the image URL while signed out of Studio. |
