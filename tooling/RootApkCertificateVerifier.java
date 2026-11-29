import com.android.apksig.ApkVerifier;
import java.io.File;
import java.security.cert.X509Certificate;
import java.util.Base64;
import java.util.List;
import javax.naming.NamingEnumeration;
import javax.naming.directory.Attribute;
import javax.naming.ldap.LdapName;
import javax.naming.ldap.Rdn;
import javax.security.auth.x500.X500Principal;

/** Read PUBLIC certificates from the SDK's actual verified current signer, never CLI labels. */
public final class RootApkCertificateVerifier {
    private static boolean isAndroidDebug(X509Certificate certificate) throws Exception {
        LdapName subject = new LdapName(certificate.getSubjectX500Principal().getName(X500Principal.RFC2253));
        for (Rdn rdn : subject.getRdns()) {
            NamingEnumeration<? extends Attribute> attributes = rdn.toAttributes().getAll();
            while (attributes.hasMore()) {
                Attribute attribute = attributes.next();
                if ("CN".equalsIgnoreCase(attribute.getID())) {
                    NamingEnumeration<?> values = attribute.getAll();
                    while (values.hasMore()) {
                        Object value = values.next();
                        if (value instanceof String && "Android Debug".equalsIgnoreCase(((String) value).trim())) {
                            return true;
                        }
                    }
                }
            }
        }
        return false;
    }

    public static void main(String[] args) {
        if (args.length != 1) {
            System.err.println("Expected one public APK path");
            System.exit(2);
        }
        try {
            ApkVerifier.Result result = new ApkVerifier.Builder(new File(args[0]))
                    .setMinCheckedPlatformVersion(21).build().verify();
            List<X509Certificate> certificates = result.getSignerCertificates();
            String encoded = null;
            boolean debug = false;
            if (certificates.size() == 1) {
                X509Certificate certificate = certificates.get(0);
                encoded = Base64.getEncoder().encodeToString(certificate.getEncoded());
                debug = isAndroidDebug(certificate);
            }
            // Base64 has no JSON control characters; no DN, SDK log, password, or key is emitted.
            String der = encoded == null ? "null" : "\"" + encoded + "\"";
            System.out.println("{\"schema\":1,\"verified\":" + result.isVerified()
                    + ",\"v1\":" + result.isVerifiedUsingV1Scheme()
                    + ",\"v2\":" + result.isVerifiedUsingV2Scheme()
                    + ",\"v3\":" + result.isVerifiedUsingV3Scheme()
                    + ",\"signer_count\":" + certificates.size()
                    + ",\"certificate_der_base64\":" + der
                    + ",\"android_debug\":" + debug + "}");
        } catch (Exception | LinkageError error) {
            // Keep all SDK exceptions/APK metadata out of logs. The caller fails closed.
            System.err.println("Public APK certificate verification failed");
            System.exit(2);
        }
    }
}
