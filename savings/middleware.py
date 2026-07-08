from django.shortcuts import redirect
from django.contrib.auth import logout
from django.utils import timezone


class AutoLogoutMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response


    def __call__(self, request):

        if request.user.is_authenticated:

            last_activity = request.session.get(
                "last_activity"
            )


            if last_activity:

                current_time = timezone.now().timestamp()

                elapsed = current_time - last_activity


                # 10 minutes = 600 seconds
                if elapsed > 600:

                    logout(request)

                    return redirect("login")


            # Update activity time
            request.session["last_activity"] = (
                timezone.now().timestamp()
            )


        response = self.get_response(request)

        return response