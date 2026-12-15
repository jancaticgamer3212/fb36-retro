// TLS unpinning for Facebook for Android 36.0.0.0.20 (2015).
// Run with: frida -U -f com.facebook.katana -l unpin.js
// Target app is 32-bit (armeabi-v7a), so frida-server must be the arm build.

Java.perform(function () {
  function log(msg) {
    console.log("[unpin] " + msg);
  }

  var TrustAll = Java.registerClass({
    name: "dev.retro.TrustAll",
    implements: [Java.use("javax.net.ssl.X509TrustManager")],
    methods: {
      checkClientTrusted: function (chain, authType) {},
      checkServerTrusted: function (chain, authType) {},
      getAcceptedIssuers: function () {
        return [];
      }
    }
  });

  try {
    var SSLContext = Java.use("javax.net.ssl.SSLContext");
    var init = SSLContext.init.overload(
      "[Ljavax.net.ssl.KeyManager;",
      "[Ljavax.net.ssl.TrustManager;",
      "java.security.SecureRandom"
    );
    init.implementation = function (km, tm, sr) {
      log("SSLContext.init -> TrustAll");
      init.call(this, km, [TrustAll.$new()], sr);
    };
  } catch (e) {
    log("SSLContext hook failed: " + e);
  }

  ["okhttp3.CertificatePinner", "com.squareup.okhttp.CertificatePinner"].forEach(function (name) {
    try {
      Java.use(name).check.overload("java.lang.String", "java.util.List").implementation = function (host) {
        log(name + ".check(" + host + ") bypassed");
      };
    } catch (e) {}
  });

  ["okhttp3.internal.tls.OkHostnameVerifier", "com.squareup.okhttp.internal.tls.OkHostnameVerifier"].forEach(function (name) {
    try {
      Java.use(name).verify.overload("java.lang.String", "javax.net.ssl.SSLSession").implementation = function () {
        return true;
      };
    } catch (e) {}
  });

  try {
    var TMI = Java.use("com.android.org.conscrypt.TrustManagerImpl");
    var ArrayList = Java.use("java.util.ArrayList");
    TMI.verifyChain.implementation = function (untrustedChain, trustAnchorChain) {
      log("TrustManagerImpl.verifyChain passthrough");
      return untrustedChain;
    };
    TMI.checkTrustedRecursive.implementation = function () {
      log("TrustManagerImpl.checkTrustedRecursive -> trusted");
      return ArrayList.$new();
    };
  } catch (e) {
    log("Conscrypt hook skipped: " + e);
  }
});

// Native BoringSSL path (Liger, MQTT). Best effort.
(function () {
  function forceResult(name, ret, retType) {
    var addr = Module.findExportByName(null, name);
    if (!addr) {
      console.log("[unpin] native: " + name + " not found");
      return;
    }
    try {
      Interceptor.replace(addr, new NativeCallback(function () {
        return ret;
      }, retType, ["pointer"]));
      console.log("[unpin] native: " + name + " -> " + ret);
    } catch (e) {
      console.log("[unpin] native hook failed " + name + ": " + e);
    }
  }

  forceResult("X509_verify_cert", 1, "int");
  forceResult("SSL_get_verify_result", 0, "long");
})();
