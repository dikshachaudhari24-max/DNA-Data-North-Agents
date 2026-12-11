#include "greetingwindow.h"

#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QVBoxLayout>

GreetingWindow::GreetingWindow()
    : guestName(new QLineEdit(this)),
      sayHello(new QPushButton("Greet", this)),
      welcomeLabel(new QLabel("Welcome", this)) {
    guestName->setObjectName("guestName");
    sayHello->setObjectName("sayHello");
    welcomeLabel->setObjectName("welcomeLabel");
    auto *layout = new QVBoxLayout(this);
    layout->addWidget(guestName);
    layout->addWidget(sayHello);
    layout->addWidget(welcomeLabel);
    connect(sayHello, &QPushButton::clicked, this, [this]() {
        welcomeLabel->setText("Hello, " + guestName->text() + "!");
    });
}
