"""Meta tags for the Dash pages: viewport plus the link preview shown when a
page is shared (Open Graph, read by WhatsApp, LinkedIn, Slack, Teams, ...).

The tab icon needs no tag: Dash picks up assets/favicon.ico by itself.
The preview image lives with the static pages, in site/og-image.png.
"""

PREVIEW_IMAGE = 'https://tell.newtexeco.nl/og-image.png'


def meta_tags(title, description):
    """Dash `meta_tags` for a page with this title and description."""
    return [
        {'name': 'viewport', 'content': 'width=device-width, initial-scale=1'},
        {'name': 'description', 'content': description},
        {'property': 'og:type', 'content': 'website'},
        {'property': 'og:site_name', 'content': 'TELL – NewTexEco'},
        {'property': 'og:title', 'content': title},
        {'property': 'og:description', 'content': description},
        {'property': 'og:image', 'content': PREVIEW_IMAGE},
        {'property': 'og:image:width', 'content': '1200'},
        {'property': 'og:image:height', 'content': '630'},
        {'name': 'twitter:card', 'content': 'summary_large_image'},
    ]
