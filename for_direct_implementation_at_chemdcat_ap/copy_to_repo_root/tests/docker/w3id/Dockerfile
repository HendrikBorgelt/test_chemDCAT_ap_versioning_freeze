# w3id.org: the server configuration and the rules of https://github.com/perma-id/w3id.org, unchanged.
# compose.yaml says which state of that repository is used.
FROM httpd:2.4
COPY --from=w3id.org tools/server/conf/httpd.conf tools/server/conf/w3id.conf /usr/local/apache2/conf/
COPY --from=w3id.org ids/nfdi-de /usr/local/apache2/htdocs/nfdi-de
RUN httpd -t
