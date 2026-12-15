package com.fbretro.manager;

import android.app.Activity;
import android.app.Application;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.widget.Button;
import android.widget.FrameLayout;

public final class RetroOverlay {
    private RetroOverlay() {
    }

    public static void install(Application app) {
        try {
            if (app == null) {
                return;
            }
            app.registerActivityLifecycleCallbacks(new Callbacks());
        } catch (Throwable ignored) {
        }
    }

    private static final class Callbacks implements Application.ActivityLifecycleCallbacks {
        public void onActivityCreated(Activity activity, Bundle savedInstanceState) {
        }

        public void onActivityStarted(Activity activity) {
        }

        public void onActivityResumed(Activity activity) {
            try {
                if (activity != null
                        && "com.facebook.katana.activity.FbMainTabActivity"
                                .equals(activity.getClass().getName())) {
                    RetroOverlay.attach(activity);
                }
            } catch (Throwable ignored) {
            }
        }

        public void onActivityPaused(Activity activity) {
        }

        public void onActivityStopped(Activity activity) {
        }

        public void onActivitySaveInstanceState(Activity activity, Bundle outState) {
        }

        public void onActivityDestroyed(Activity activity) {
        }
    }

    public static void attach(final Activity activity) {
        try {
            if (activity == null) {
                return;
            }
            Window w = activity.getWindow();
            if (w == null) {
                return;
            }
            View decor = w.getDecorView();
            if (!(decor instanceof FrameLayout)) {
                return;
            }
            FrameLayout parent = (FrameLayout) decor;
            if (parent.findViewWithTag("retro_overlay_button") != null) {
                return;
            }

            float d = activity.getResources().getDisplayMetrics().density;
            int size = (int) (52 * d + 0.5f);
            int margin = (int) (10 * d + 0.5f);

            FrameLayout container = parent;

            Button btn = new Button(activity);
            btn.setTag("retro_overlay_button");
            btn.setText("Retro");
            btn.setAllCaps(false);
            btn.setTextColor(Color.WHITE);
            btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
            btn.setPadding(0, 0, 0, 0);
            GradientDrawable bg = new GradientDrawable();
            bg.setShape(GradientDrawable.OVAL);
            bg.setColor(Color.parseColor("#E63b5998"));
            bg.setStroke((int) (2 * d + 0.5f), Color.WHITE);
            btn.setBackground(bg);
            btn.setMinWidth(0);
            btn.setMinHeight(0);
            btn.setOnClickListener(new View.OnClickListener() {
                public void onClick(View v) {
                    try {
                        activity.startActivity(new Intent(activity, RetroManagerActivity.class));
                    } catch (Throwable ignored) {
                    }
                }
            });

            FrameLayout.LayoutParams blp = new FrameLayout.LayoutParams(size, size);
            blp.gravity = Gravity.BOTTOM | Gravity.END;
            blp.bottomMargin = (int) (76 * d + 0.5f);
            blp.rightMargin = margin;
            container.addView(btn, blp);
        } catch (Throwable ignored) {
        }
    }
}
